use axum::body::Body;
use axum::extract::{Path as AxumPath, Query, Request, State};
use axum::http::{header, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use base64::engine::general_purpose::STANDARD as BASE64_STD;
use base64::Engine;
use bytes::Bytes;
use grammers_client::media::{Downloadable, Media, PhotoSize};
use grammers_client::message::InputMessage;
use grammers_client::peer::Peer;
use grammers_client::{Client, SignInError};
use grammers_mtsender::SenderPool;
use grammers_session::types::{PeerId, PeerRef};
use grammers_session::Session;
use grammers_tl_types as tl;
use percent_encoding::{utf8_percent_encode, AsciiSet, CONTROLS};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::Arc;
use subtle::ConstantTimeEq;
use tokio::sync::RwLock;

use crate::cache::{DiskLruCache, RamRingCache, CHUNK_PAGE_SIZE};
use crate::range::{parse_http_range, RangeOutcome};
use crate::safety::{extract_flood_wait_secs, AntiBanPacer};
use crate::session::{
    make_connection_params, session_file_path, zeroize_bytes, AccountProfile, MultiAccountPool,
    PendingLogin, MAX_SLOTS,
};
use crate::stream::{extract_stream_meta_from_message, MediaStreamMeta, StreamEngine};
use crate::upload::{random_hex_id, UploadEngine};

const FILENAME_ENCODE_SET: &AsciiSet = &CONTROLS
    .add(b' ')
    .add(b'"')
    .add(b'#')
    .add(b'%')
    .add(b'/')
    .add(b'?')
    .add(b'\\')
    .add(b'<')
    .add(b'>')
    .add(b'[')
    .add(b']')
    .add(b'{')
    .add(b'}')
    .add(b'|')
    .add(b'^')
    .add(b'`');

#[derive(Clone)]
pub struct ApiConfig {
    pub api_id: i32,
    pub api_hash: String,
}

pub struct AppState {
    pub files_dir: PathBuf,
    pub auth_token: String,
    pub stream_token: String,
    pub bound_port: AtomicU16,
    pub api_config: RwLock<Option<ApiConfig>>,
    pub pool: Arc<MultiAccountPool>,
    pub pacer: Arc<AntiBanPacer>,
    pub ram_cache: Arc<RamRingCache>,
    pub disk_cache: Arc<DiskLruCache>,
    pub stream_engine: Arc<StreamEngine>,
    pub upload_engine: Arc<UploadEngine>,
}

pub type ApiError = (StatusCode, Json<serde_json::Value>);

fn api_err(status: StatusCode, code: &str, message: impl Into<String>) -> ApiError {
    (
        status,
        Json(serde_json::json!({
            "error": code,
            "message": message.into(),
        })),
    )
}

pub fn constant_time_token_match(expected: &str, provided: &str) -> bool {
    if expected.is_empty() || provided.len() != expected.len() {
        return false;
    }
    bool::from(provided.as_bytes().ct_eq(expected.as_bytes()))
}

async fn auth_middleware(
    State(state): State<Arc<AppState>>,
    req: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    let provided = req
        .headers()
        .get("X-Core-Token")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if constant_time_token_match(&state.auth_token, provided) {
        Ok(next.run(req).await)
    } else {
        Err(StatusCode::UNAUTHORIZED)
    }
}

pub fn build_app_state(
    files_dir: PathBuf,
    cache_dir: PathBuf,
    cache_max_mb: u64,
    auth_token: String,
    mut session_key: [u8; 32],
) -> Result<Arc<AppState>, String> {
    if let Err(e) = std::fs::create_dir_all(&files_dir) {
        zeroize_bytes(&mut session_key);
        return Err(format!("create filesDir {files_dir:?}: {e}"));
    }
    if let Err(e) = std::fs::create_dir_all(files_dir.join("sessions")) {
        zeroize_bytes(&mut session_key);
        return Err(format!("create sessions dir: {e}"));
    }

    let ram_cache = Arc::new(RamRingCache::new(crate::cache::DEFAULT_RAM_CACHE_BYTES));
    let disk_cache = match DiskLruCache::new(&cache_dir, cache_max_mb) {
        Ok(dc) => Arc::new(dc),
        Err(e) => {
            zeroize_bytes(&mut session_key);
            return Err(e);
        }
    };
    let pacer = Arc::new(AntiBanPacer::new(16.0, 48.0, 24.0));
    let stream_engine = Arc::new(StreamEngine::new(
        Arc::clone(&ram_cache),
        Arc::clone(&disk_cache),
        Arc::clone(&pacer),
    ));
    let upload_engine = Arc::new(UploadEngine::new(Arc::clone(&pacer), 8));
    let pool = Arc::new(MultiAccountPool::new(session_key));
    zeroize_bytes(&mut session_key);

    Ok(Arc::new(AppState {
        files_dir,
        auth_token,
        stream_token: random_hex_id(24),
        bound_port: AtomicU16::new(0),
        api_config: RwLock::new(None),
        pool,
        pacer,
        ram_cache,
        disk_cache,
        stream_engine,
        upload_engine,
    }))
}

pub fn build_router(state: Arc<AppState>) -> Router {
    let v1 = Router::new()
        .route("/health", get(health_handler))
        .route("/config/api", post(config_api_handler))
        .route("/accounts", get(accounts_handler))
        .route("/accounts/restore", post(restore_account_handler))
        .route("/auth/send-code", post(send_code_handler))
        .route("/auth/sign-in", post(sign_in_handler))
        .route("/auth/2fa", post(two_fa_handler))
        .route("/auth/logout", post(logout_handler))
        .route("/dialogs", get(dialogs_handler))
        .route("/chats/{chatId}/messages", get(messages_handler))
        .route("/chats/{chatId}/send", post(send_message_handler))
        .route("/thumb/{chatId}/{messageId}", get(thumb_handler))
        .route("/stream/url", post(stream_url_handler))
        .route("/upload/start", post(upload_start_handler))
        .route("/tasks", get(tasks_list_handler))
        .route("/tasks/{taskId}", get(task_get_handler))
        .route("/cache/config", post(cache_config_handler))
        .route("/cache/clear", post(cache_clear_handler))
        .route_layer(middleware::from_fn_with_state(
            Arc::clone(&state),
            auth_middleware,
        ));

    Router::new()
        .nest("/v1", v1)
        .route(
            "/stream/{streamToken}/{chatId}/{messageId}/{filename}",
            get(stream_proxy_handler),
        )
        .with_state(state)
}

#[derive(Serialize)]
struct HealthResponse {
    status: &'static str,
    port: u16,
    active_accounts: usize,
    ram_cache_bytes: u64,
    disk_cache_bytes: u64,
    disk_cache_max_mb: u64,
    throughput_mbs: f64,
    api_configured: bool,
}

async fn health_handler(State(state): State<Arc<AppState>>) -> Json<HealthResponse> {
    let active_accounts = state.pool.active_account_count().await;
    let api_configured = state.api_config.read().await.is_some();
    Json(HealthResponse {
        status: "ok",
        port: state.bound_port.load(Ordering::Relaxed),
        active_accounts,
        ram_cache_bytes: state.ram_cache.current_bytes(),
        disk_cache_bytes: state.disk_cache.current_bytes(),
        disk_cache_max_mb: state.disk_cache.max_mb(),
        throughput_mbs: state.pacer.get_throughput_mbs(),
        api_configured,
    })
}

#[derive(Deserialize)]
struct ConfigApiRequest {
    api_id: i32,
    api_hash: String,
}

async fn config_api_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<ConfigApiRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let hash = req.api_hash.trim().to_string();
    if req.api_id <= 0 || hash.is_empty() {
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "INVALID_API_CONFIG",
            "api_id must be positive and api_hash cannot be empty",
        ));
    }
    *state.api_config.write().await = Some(ApiConfig {
        api_id: req.api_id,
        api_hash: hash,
    });
    Ok(Json(serde_json::json!({
        "success": true,
        "api_id": req.api_id,
    })))
}

async fn require_api_config(state: &AppState) -> Result<ApiConfig, ApiError> {
    state.api_config.read().await.clone().ok_or_else(|| {
        api_err(
            StatusCode::BAD_REQUEST,
            "API_NOT_CONFIGURED",
            "Call POST /v1/config/api first",
        )
    })
}

fn validate_slot(slot: usize) -> Result<usize, ApiError> {
    if slot >= MAX_SLOTS {
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "INVALID_SLOT",
            format!("slot must be within 0..{}", MAX_SLOTS - 1),
        ));
    }
    Ok(slot)
}

async fn fetch_account_profile(client: &Client) -> Result<AccountProfile, String> {
    let me = tokio::time::timeout(std::time::Duration::from_secs(12), client.get_me())
        .await
        .map_err(|_| "get_me timed out".to_string())?
        .map_err(|e| format!("get_me failed: {e}"))?;
    let user_id = me.id().bare_id().unwrap_or(0);
    let name = {
        let full = me.full_name();
        if full.trim().is_empty() {
            me.username().unwrap_or("Telegram User").to_string()
        } else {
            full
        }
    };
    let is_premium = match &me.raw {
        tl::enums::User::User(u) => u.premium,
        tl::enums::User::Empty(_) => false,
    };
    Ok(AccountProfile {
        user_id,
        name,
        username: me.username().map(|s| s.to_string()),
        phone: me.phone().map(|s| s.to_string()),
        is_premium,
    })
}

async fn accounts_handler(State(state): State<Arc<AppState>>) -> Json<serde_json::Value> {
    let accounts = state.pool.list_summaries(&state.files_dir).await;
    Json(serde_json::json!({ "accounts": accounts }))
}

#[derive(Deserialize)]
struct SlotRequest {
    slot: usize,
}

async fn restore_account_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<SlotRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let slot = validate_slot(req.slot)?;
    let cfg = require_api_config(&state).await?;
    let path = session_file_path(&state.files_dir, slot);
    if !path.exists() {
        return Err(api_err(
            StatusCode::NOT_FOUND,
            "NO_SAVED_SESSION",
            format!("No saved session for slot {slot}"),
        ));
    }

    let session = Arc::new(
        state
            .pool
            .open_slot_session(&state.files_dir, slot)
            .map_err(|e| {
                api_err(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "SESSION_READ_ERROR",
                    e.to_string(),
                )
            })?,
    );
    if !session.has_home_auth_key() {
        return Err(api_err(
            StatusCode::UNAUTHORIZED,
            "SESSION_EMPTY",
            format!("Saved session for slot {slot} has no auth key"),
        ));
    }

    let entry = state
        .pool
        .spawn_multi_lane_slot(slot, Arc::clone(&session), cfg.api_id, None, false)
        .await;

    let authorized = tokio::time::timeout(
        std::time::Duration::from_secs(15),
        entry.express_client.is_authorized(),
    )
    .await
    .map_err(|_| {
        api_err(
            StatusCode::GATEWAY_TIMEOUT,
            "RESTORE_TIMEOUT",
            "Timed out verifying Telegram session",
        )
    })?
    .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "TELEGRAM_ERROR", e.to_string()))?;

    if !authorized {
        state.pool.remove_slot(slot).await;
        return Err(api_err(
            StatusCode::UNAUTHORIZED,
            "SESSION_UNAUTHORIZED",
            format!("Session for slot {slot} is no longer authorized"),
        ));
    }

    let profile = fetch_account_profile(&entry.express_client)
        .await
        .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "PROFILE_ERROR", e))?;
    entry.authorized.store(true, Ordering::Release);
    *entry.profile.write().await = Some(profile.clone());
    state.stream_engine.clear_authed_dcs_for_slot(slot).await;

    Ok(Json(serde_json::json!({
        "success": true,
        "slot": slot,
        "authorized": true,
        "user_id": profile.user_id,
        "name": profile.name,
        "username": profile.username,
        "phone": profile.phone,
        "is_premium": profile.is_premium,
    })))
}

#[derive(Deserialize)]
struct SendCodeRequest {
    slot: usize,
    phone: String,
}

async fn send_code_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<SendCodeRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let slot = validate_slot(req.slot)?;
    let cfg = require_api_config(&state).await?;
    let phone = req.phone.trim().to_string();
    if phone.is_empty() {
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "INVALID_PHONE",
            "Phone number required",
        ));
    }

    let session = Arc::new(
        state
            .pool
            .new_staged_slot_session(&state.files_dir, slot)
            .map_err(|e| api_err(StatusCode::BAD_REQUEST, "INVALID_SLOT", e.to_string()))?,
    );
    let sender_pool =
        SenderPool::with_configuration(Arc::clone(&session), cfg.api_id, make_connection_params());
    let handle = sender_pool.handle;
    let join = tokio::spawn(sender_pool.runner.run());
    let client = Client::new(handle);

    let login_res = tokio::time::timeout(
        std::time::Duration::from_secs(20),
        client.request_login_code(&phone, &cfg.api_hash),
    )
    .await;

    let login_token = match login_res {
        Ok(Ok(tok)) => tok,
        Ok(Err(e)) => {
            client.disconnect();
            join.abort();
            let err_str = format!("{e:?}");
            if let Some(secs) = extract_flood_wait_secs(&err_str) {
                return Err(api_err(
                    StatusCode::TOO_MANY_REQUESTS,
                    "FLOOD_WAIT",
                    format!("Please wait {secs} seconds before requesting code"),
                ));
            }
            return Err(api_err(
                StatusCode::BAD_REQUEST,
                "SEND_CODE_FAILED",
                format!("{e}"),
            ));
        }
        Err(_) => {
            client.disconnect();
            join.abort();
            return Err(api_err(
                StatusCode::GATEWAY_TIMEOUT,
                "SEND_CODE_TIMEOUT",
                "Timed out requesting login code from Telegram",
            ));
        }
    };

    let token_id = random_hex_id(16);
    state
        .pool
        .insert_pending_login(
            token_id.clone(),
            PendingLogin {
                slot,
                session,
                client,
                runner_abort: join.abort_handle(),
                login_token: Some(login_token),
                password_token: None,
            },
        )
        .await;

    Ok(Json(serde_json::json!({ "login_token_id": token_id })))
}

#[derive(Deserialize)]
struct SignInRequest {
    slot: usize,
    #[allow(dead_code)]
    phone: Option<String>,
    code: String,
    login_token_id: String,
}

async fn finalize_login_slot(
    state: &AppState,
    slot: usize,
    api_id: i32,
    pending: PendingLogin,
) -> Result<AccountProfile, ApiError> {
    let session = Arc::clone(&pending.session);
    session.enable_and_save().map_err(|e| {
        api_err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "SESSION_SAVE_ERROR",
            e.to_string(),
        )
    })?;

    let profile = fetch_account_profile(&pending.client)
        .await
        .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "PROFILE_ERROR", e))?;

    // Disconnect single-lane auth pool cleanly and spawn full multi-lane Turbo pool
    pending.abort();

    let entry = state
        .pool
        .spawn_multi_lane_slot(slot, session, api_id, Some(profile.clone()), true)
        .await;
    *entry.profile.write().await = Some(profile.clone());
    state.stream_engine.clear_authed_dcs_for_slot(slot).await;
    Ok(profile)
}

async fn sign_in_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<SignInRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let slot = validate_slot(req.slot)?;
    let cfg = require_api_config(&state).await?;
    let mut pending = state
        .pool
        .take_pending_login(&req.login_token_id)
        .await
        .ok_or_else(|| {
            api_err(
                StatusCode::NOT_FOUND,
                "LOGIN_TOKEN_NOT_FOUND",
                "Invalid or expired login_token_id",
            )
        })?;

    if pending.slot != slot {
        state
            .pool
            .restore_pending_login(req.login_token_id, pending)
            .await;
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "SLOT_MISMATCH",
            "login_token_id belongs to another slot",
        ));
    }

    let Some(login_token) = pending.login_token.take() else {
        state
            .pool
            .restore_pending_login(req.login_token_id, pending)
            .await;
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "PASSWORD_REQUIRED",
            "Account already awaiting 2FA password via /v1/auth/2fa",
        ));
    };

    let res = tokio::time::timeout(
        std::time::Duration::from_secs(20),
        pending.client.sign_in(&login_token, req.code.trim()),
    )
    .await;

    match res {
        Ok(Ok(_user)) => {
            let profile = finalize_login_slot(&state, slot, cfg.api_id, pending).await?;
            Ok(Json(serde_json::json!({
                "status": "authorized",
                "user_id": profile.user_id,
                "name": profile.name,
                "username": profile.username,
                "phone": profile.phone,
                "is_premium": profile.is_premium,
            })))
        }
        Ok(Err(SignInError::PasswordRequired(pw_token))) => {
            let hint = pw_token.hint().map(|s| s.to_string());
            pending.password_token = Some(pw_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Ok(Json(serde_json::json!({
                "status": "password_required",
                "hint": hint,
            })))
        }
        Ok(Err(SignInError::InvalidCode)) => {
            pending.login_token = Some(login_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Err(api_err(
                StatusCode::BAD_REQUEST,
                "INVALID_CODE",
                "Invalid verification code",
            ))
        }
        Ok(Err(SignInError::SignUpRequired)) => {
            pending.abort();
            Err(api_err(
                StatusCode::BAD_REQUEST,
                "SIGN_UP_REQUIRED",
                "This phone number is not registered on Telegram; sign up via official Telegram app first",
            ))
        }
        Ok(Err(SignInError::InvalidPassword(pw_token))) => {
            pending.password_token = Some(pw_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Err(api_err(
                StatusCode::BAD_REQUEST,
                "INVALID_PASSWORD",
                "Invalid password",
            ))
        }
        Ok(Err(SignInError::Other(e))) => {
            pending.login_token = Some(login_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Err(api_err(
                StatusCode::BAD_GATEWAY,
                "SIGN_IN_ERROR",
                format!("{e}"),
            ))
        }
        Err(_) => {
            pending.login_token = Some(login_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Err(api_err(
                StatusCode::GATEWAY_TIMEOUT,
                "SIGN_IN_TIMEOUT",
                "Sign-in timed out",
            ))
        }
    }
}

#[derive(Deserialize)]
struct TwoFaRequest {
    slot: usize,
    password: String,
    login_token_id: String,
}

async fn two_fa_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<TwoFaRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let slot = validate_slot(req.slot)?;
    let cfg = require_api_config(&state).await?;
    let mut pending = state
        .pool
        .take_pending_login(&req.login_token_id)
        .await
        .ok_or_else(|| {
            api_err(
                StatusCode::NOT_FOUND,
                "LOGIN_TOKEN_NOT_FOUND",
                "Invalid or expired login_token_id",
            )
        })?;

    if pending.slot != slot {
        state
            .pool
            .restore_pending_login(req.login_token_id, pending)
            .await;
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "SLOT_MISMATCH",
            "login_token_id belongs to another slot",
        ));
    }

    let Some(pw_token) = pending.password_token.take() else {
        state
            .pool
            .restore_pending_login(req.login_token_id, pending)
            .await;
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "NO_PASSWORD_TOKEN",
            "2FA was not requested for this login_token_id",
        ));
    };

    let res = tokio::time::timeout(
        std::time::Duration::from_secs(20),
        pending
            .client
            .check_password(pw_token, req.password.as_bytes()),
    )
    .await;

    match res {
        Ok(Ok(_user)) => {
            let profile = finalize_login_slot(&state, slot, cfg.api_id, pending).await?;
            Ok(Json(serde_json::json!({
                "status": "authorized",
                "user_id": profile.user_id,
                "name": profile.name,
                "username": profile.username,
                "phone": profile.phone,
                "is_premium": profile.is_premium,
            })))
        }
        Ok(Err(SignInError::InvalidPassword(new_token))) => {
            pending.password_token = Some(new_token);
            state
                .pool
                .restore_pending_login(req.login_token_id, pending)
                .await;
            Err(api_err(
                StatusCode::BAD_REQUEST,
                "INVALID_PASSWORD",
                "Incorrect 2FA password",
            ))
        }
        Ok(Err(e)) => {
            pending.abort();
            Err(api_err(
                StatusCode::BAD_GATEWAY,
                "TWO_FA_ERROR",
                format!("{e}"),
            ))
        }
        Err(_) => {
            pending.abort();
            Err(api_err(
                StatusCode::GATEWAY_TIMEOUT,
                "TWO_FA_TIMEOUT",
                "2FA verification timed out",
            ))
        }
    }
}

async fn logout_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<SlotRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let slot = validate_slot(req.slot)?;
    if let Some(entry) = state.pool.get_slot(slot).await {
        let _ = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            entry.express_client.sign_out(),
        )
        .await;
    }
    state.pool.remove_slot(slot).await;
    state.stream_engine.clear_authed_dcs_for_slot(slot).await;
    let path = session_file_path(&state.files_dir, slot);
    if path.exists() {
        let _ = std::fs::remove_file(&path);
    }
    Ok(Json(serde_json::json!({ "success": true })))
}

#[derive(Deserialize)]
struct DialogsQuery {
    limit: Option<usize>,
    query: Option<String>,
}

#[derive(Serialize)]
struct DialogDto {
    chat_id: i64,
    title: String,
    username: Option<String>,
    kind: &'static str,
    unread_count: i32,
}

async fn dialogs_handler(
    State(state): State<Arc<AppState>>,
    Query(q): Query<DialogsQuery>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let client = state.pool.primary_client().await.ok_or_else(|| {
        api_err(
            StatusCode::SERVICE_UNAVAILABLE,
            "NO_PRIMARY_ACCOUNT",
            "Slot 0 primary account not connected",
        )
    })?;

    let limit = q.query_limit();
    let filter_q = q
        .query
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.to_lowercase());

    let fetch_cap = if filter_q.is_some() { 300 } else { limit };
    let mut iter = client.iter_dialogs().limit(fetch_cap);
    let mut dialogs = Vec::new();

    while let Some(dialog) = iter
        .next()
        .await
        .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "DIALOGS_FAILED", e.to_string()))?
    {
        let Some(chat_id) = dialog.peer_id().bot_api_dialog_id() else {
            continue;
        };
        let peer = dialog.peer();
        let title = match peer {
            Peer::User(u) => {
                let full = u.full_name();
                if full.trim().is_empty() {
                    u.username().unwrap_or("User").to_string()
                } else {
                    full
                }
            }
            _ => peer.name().unwrap_or("Chat").to_string(),
        };
        let username = peer.username().map(|s| s.to_string());
        let kind = match peer {
            Peer::User(_) => "user",
            Peer::Group(_) => "group",
            Peer::Channel(_) | Peer::Community(_) => "channel",
        };
        let unread_count = match &dialog.raw {
            tl::enums::Dialog::Dialog(d) => d.unread_count,
            _ => 0,
        };

        if let Some(ref needle) = filter_q {
            let title_match = title.to_lowercase().contains(needle);
            let user_match = username
                .as_deref()
                .map(|u| u.to_lowercase().contains(needle))
                .unwrap_or(false);
            if !title_match && !user_match {
                continue;
            }
        }

        dialogs.push(DialogDto {
            chat_id,
            title,
            username,
            kind,
            unread_count,
        });
        if dialogs.len() >= limit {
            break;
        }
    }

    Ok(Json(serde_json::json!({ "dialogs": dialogs })))
}

impl DialogsQuery {
    fn query_limit(&self) -> usize {
        self.limit.unwrap_or(100).clamp(1, 500)
    }
}

async fn resolve_peer_ref(
    state: &AppState,
    chat_id: i64,
) -> Result<(Arc<crate::session::SlotEntry>, PeerRef), ApiError> {
    let slot0 = state.pool.primary_slot().await.ok_or_else(|| {
        api_err(
            StatusCode::SERVICE_UNAVAILABLE,
            "NO_PRIMARY_ACCOUNT",
            "Slot 0 primary account not connected",
        )
    })?;
    let peer_id = PeerId::from_bot_api_dialog_id(chat_id).ok_or_else(|| {
        api_err(
            StatusCode::BAD_REQUEST,
            "INVALID_CHAT_ID",
            format!("Invalid chat_id: {chat_id}"),
        )
    })?;
    if let Ok(Some(r)) = slot0.session.peer_ref(peer_id).await {
        return Ok((slot0, r));
    }

    // Warm peer cache from dialogs once if not yet cached in session
    let mut iter = slot0.express_client.iter_dialogs().limit(150);
    while let Ok(Some(d)) = iter.next().await {
        if d.peer_id() == peer_id {
            return Ok((slot0, d.peer_ref()));
        }
    }

    if let Ok(Some(r)) = slot0.session.peer_ref(peer_id).await {
        return Ok((slot0, r));
    }
    Ok((slot0, peer_id.to_ambient_ref()))
}

#[derive(Deserialize)]
struct MessagesQuery {
    limit: Option<usize>,
    offset_id: Option<i32>,
    filter: Option<String>,
    q: Option<String>,
}

#[derive(Serialize)]
struct MediaDto {
    kind: &'static str,
    filename: Option<String>,
    mime_type: String,
    size_bytes: u64,
    duration_secs: Option<f64>,
    width: Option<i32>,
    height: Option<i32>,
    dc_id: i32,
    doc_id: i64,
    access_hash: i64,
    file_ref_b64: String,
    has_thumb: bool,
}

#[derive(Serialize)]
struct MessageDto {
    message_id: i32,
    chat_id: i64,
    date: i64,
    sender_name: String,
    text: String,
    links: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    media: Option<MediaDto>,
}

fn is_video_filename(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    lower.ends_with(".mp4")
        || lower.ends_with(".mkv")
        || lower.ends_with(".avi")
        || lower.ends_with(".mov")
        || lower.ends_with(".webm")
        || lower.ends_with(".m4v")
        || lower.ends_with(".ts")
        || lower.ends_with(".flv")
}

fn utf16_slice(text: &str, offset: i32, length: i32) -> Option<String> {
    if offset < 0 || length <= 0 {
        return None;
    }
    let units: Vec<u16> = text.encode_utf16().collect();
    let start = offset as usize;
    let end = start.saturating_add(length as usize).min(units.len());
    if start >= end {
        return None;
    }
    Some(String::from_utf16_lossy(&units[start..end]))
}

fn extract_links(msg: &grammers_client::message::Message) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut links = Vec::new();
    let text = msg.text();

    if let Some(entities) = msg.fmt_entities() {
        for ent in entities {
            match ent {
                tl::enums::MessageEntity::Url(u) => {
                    if let Some(s) = utf16_slice(text, u.offset, u.length) {
                        let trimmed = s.trim().to_string();
                        if !trimmed.is_empty() && seen.insert(trimmed.clone()) {
                            links.push(trimmed);
                        }
                    }
                }
                tl::enums::MessageEntity::TextUrl(u) => {
                    let trimmed = u.url.trim().to_string();
                    if !trimmed.is_empty() && seen.insert(trimmed.clone()) {
                        links.push(trimmed);
                    }
                }
                _ => {}
            }
        }
    }

    if let Some(Media::WebPage(wp)) = msg.media() {
        if let tl::enums::WebPage::Page(page) = &wp.raw.webpage {
            let trimmed = page.url.trim().to_string();
            if !trimmed.is_empty() && seen.insert(trimmed.clone()) {
                links.push(trimmed);
            }
        }
    }

    links
}

fn serialize_media(msg: &grammers_client::message::Message) -> Option<MediaDto> {
    match msg.media()? {
        Media::Document(doc) => {
            let tl::enums::Document::Document(d) = doc.raw.document.as_ref()? else {
                return None;
            };
            let filename = doc.name().map(|s| s.to_string());
            let mime = if d.mime_type.is_empty() {
                "application/octet-stream".to_string()
            } else {
                d.mime_type.clone()
            };
            let kind = if doc.raw.video
                || mime.starts_with("video/")
                || filename.as_deref().map(is_video_filename).unwrap_or(false)
            {
                "video"
            } else if doc.raw.voice {
                "voice"
            } else if mime.starts_with("audio/") {
                "audio"
            } else {
                "document"
            };
            let (width, height) = doc
                .resolution()
                .map(|(w, h)| (Some(w), Some(h)))
                .unwrap_or((None, None));
            let has_thumb = !doc.thumbs().is_empty();
            Some(MediaDto {
                kind,
                filename,
                mime_type: mime,
                size_bytes: d.size.max(0) as u64,
                duration_secs: doc.duration(),
                width,
                height,
                dc_id: d.dc_id,
                doc_id: d.id,
                access_hash: d.access_hash,
                file_ref_b64: BASE64_STD.encode(&d.file_reference),
                has_thumb,
            })
        }
        Media::Sticker(st) => {
            let tl::enums::Document::Document(d) = st.document.raw.document.as_ref()? else {
                return None;
            };
            let (width, height) = st
                .document
                .resolution()
                .map(|(w, h)| (Some(w), Some(h)))
                .unwrap_or((None, None));
            Some(MediaDto {
                kind: "sticker",
                filename: st.document.name().map(|s| s.to_string()),
                mime_type: if d.mime_type.is_empty() {
                    "image/webp".to_string()
                } else {
                    d.mime_type.clone()
                },
                size_bytes: d.size.max(0) as u64,
                duration_secs: None,
                width,
                height,
                dc_id: d.dc_id,
                doc_id: d.id,
                access_hash: d.access_hash,
                file_ref_b64: BASE64_STD.encode(&d.file_reference),
                has_thumb: !st.document.thumbs().is_empty(),
            })
        }
        Media::Photo(photo) => {
            let tl::enums::Photo::Photo(p) = photo.raw.photo.as_ref()? else {
                return None;
            };
            let thumbs = photo.thumbs();
            let (mut width, mut height) = (None, None);
            let mut max_size = 0u64;
            for t in &thumbs {
                let sz = t.size() as u64;
                if sz >= max_size {
                    max_size = sz;
                    match t {
                        PhotoSize::Size(s) => {
                            width = Some(s.width);
                            height = Some(s.height);
                        }
                        PhotoSize::Cached(c) => {
                            width = Some(c.width);
                            height = Some(c.height);
                        }
                        PhotoSize::Progressive(pr) => {
                            width = Some(pr.width);
                            height = Some(pr.height);
                        }
                        _ => {}
                    }
                }
            }
            Some(MediaDto {
                kind: "photo",
                filename: Some(format!("photo_{}.jpg", p.id)),
                mime_type: "image/jpeg".to_string(),
                size_bytes: max_size,
                duration_secs: None,
                width,
                height,
                dc_id: p.dc_id,
                doc_id: p.id,
                access_hash: p.access_hash,
                file_ref_b64: BASE64_STD.encode(&p.file_reference),
                has_thumb: !thumbs.is_empty(),
            })
        }
        _ => None,
    }
}

fn serialize_message(chat_id: i64, msg: &grammers_client::message::Message) -> MessageDto {
    let sender_name = if let Some(sender) = msg.sender() {
        match sender {
            Peer::User(u) => {
                let full = u.full_name();
                if full.trim().is_empty() {
                    u.username().unwrap_or("User").to_string()
                } else {
                    full
                }
            }
            other => other.name().unwrap_or("Channel").to_string(),
        }
    } else if let Some(author) = msg.post_author() {
        author.to_string()
    } else if let Some(peer) = msg.peer() {
        peer.name().unwrap_or("Channel").to_string()
    } else {
        String::new()
    };

    MessageDto {
        message_id: msg.id(),
        chat_id,
        date: msg.date().as_second(),
        sender_name,
        text: msg.text().to_string(),
        links: extract_links(msg),
        media: serialize_media(msg),
    }
}

async fn messages_handler(
    State(state): State<Arc<AppState>>,
    AxumPath(chat_id): AxumPath<i64>,
    Query(q): Query<MessagesQuery>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let (slot0, peer_ref) = resolve_peer_ref(&state, chat_id).await?;
    let client = slot0.express_client.clone();
    let limit = q.limit.unwrap_or(40).clamp(1, 100);
    let offset_id = q.offset_id.unwrap_or(0);
    let filter_str = q
        .filter
        .as_deref()
        .unwrap_or("all")
        .trim()
        .to_ascii_lowercase();
    let query_str = q.q.as_deref().unwrap_or("").trim().to_string();

    let mut collected: Vec<MessageDto> = Vec::new();
    let mut seen_ids: HashSet<i32> = HashSet::new();

    if filter_str == "video" {
        let mut v_iter = client
            .search_messages(peer_ref)
            .filter(tl::enums::MessagesFilter::InputMessagesFilterVideo)
            .offset_id(offset_id)
            .limit(limit);
        if !query_str.is_empty() {
            v_iter = v_iter.query(&query_str);
        }
        let mut d_iter = client
            .search_messages(peer_ref)
            .filter(tl::enums::MessagesFilter::InputMessagesFilterDocument)
            .offset_id(offset_id)
            .limit(limit);
        if !query_str.is_empty() {
            d_iter = d_iter.query(&query_str);
        }

        while let Some(m) = v_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                let dto = serialize_message(chat_id, &m);
                if dto.media.is_some() {
                    collected.push(dto);
                }
            }
        }
        while let Some(m) = d_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                let dto = serialize_message(chat_id, &m);
                if dto
                    .media
                    .as_ref()
                    .map(|md| md.kind == "video")
                    .unwrap_or(false)
                {
                    collected.push(dto);
                }
            }
        }
        collected.sort_by_key(|b| std::cmp::Reverse(b.message_id));
        collected.truncate(limit);
    } else if filter_str == "media" {
        let mut m_iter = client
            .search_messages(peer_ref)
            .filter(tl::enums::MessagesFilter::InputMessagesFilterPhotoVideo)
            .offset_id(offset_id)
            .limit(limit);
        if !query_str.is_empty() {
            m_iter = m_iter.query(&query_str);
        }
        let mut d_iter = client
            .search_messages(peer_ref)
            .filter(tl::enums::MessagesFilter::InputMessagesFilterDocument)
            .offset_id(offset_id)
            .limit(limit);
        if !query_str.is_empty() {
            d_iter = d_iter.query(&query_str);
        }

        while let Some(m) = m_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                let dto = serialize_message(chat_id, &m);
                if dto.media.is_some() {
                    collected.push(dto);
                }
            }
        }
        while let Some(m) = d_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                let dto = serialize_message(chat_id, &m);
                if dto.media.is_some() {
                    collected.push(dto);
                }
            }
        }
        collected.sort_by_key(|b| std::cmp::Reverse(b.message_id));
        collected.truncate(limit);
    } else if !query_str.is_empty() {
        let mut s_iter = client
            .search_messages(peer_ref)
            .query(&query_str)
            .offset_id(offset_id)
            .limit(limit);
        while let Some(m) = s_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                collected.push(serialize_message(chat_id, &m));
            }
        }
    } else {
        let mut m_iter = client
            .iter_messages(peer_ref)
            .offset_id(offset_id)
            .limit(limit);
        while let Some(m) = m_iter
            .next()
            .await
            .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "MESSAGES_FAILED", e.to_string()))?
        {
            if seen_ids.insert(m.id()) {
                collected.push(serialize_message(chat_id, &m));
            }
        }
    }

    Ok(Json(serde_json::json!({ "messages": collected })))
}

#[derive(Deserialize)]
struct SendMessageRequest {
    text: String,
    reply_to: Option<i32>,
}

async fn send_message_handler(
    State(state): State<Arc<AppState>>,
    AxumPath(chat_id): AxumPath<i64>,
    Json(req): Json<SendMessageRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    if req.text.trim().is_empty() {
        return Err(api_err(
            StatusCode::BAD_REQUEST,
            "EMPTY_MESSAGE",
            "Message text cannot be empty",
        ));
    }
    let (slot0, peer_ref) = resolve_peer_ref(&state, chat_id).await?;
    let mut input = InputMessage::new().text(req.text);
    if let Some(reply_id) = req.reply_to {
        input = input.reply_to(Some(reply_id));
    }
    let sent = slot0
        .express_client
        .send_message(peer_ref, input)
        .await
        .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "SEND_FAILED", e.to_string()))?;

    Ok(Json(serde_json::json!({
        "success": true,
        "message_id": sent.id(),
    })))
}

async fn download_photo_size_bytes(client: &Client, thumb: &PhotoSize) -> Option<Vec<u8>> {
    if let Some(data) = thumb.to_data() {
        if !data.is_empty() {
            return Some(data);
        }
    }
    if thumb.to_raw_input_location().is_some() {
        let mut dl = client.iter_download(thumb);
        let mut out = Vec::new();
        while let Ok(Some(chunk)) = dl.next().await {
            out.extend_from_slice(&chunk);
            if out.len() > 2 * 1024 * 1024 {
                break;
            }
        }
        if !out.is_empty() {
            return Some(out);
        }
    }
    None
}

async fn thumb_handler(
    State(state): State<Arc<AppState>>,
    AxumPath((chat_id, message_id)): AxumPath<(i64, i32)>,
) -> Result<Response, ApiError> {
    if let Some(cached) = state.disk_cache.get_thumb(chat_id, message_id) {
        return Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "image/jpeg")
            .header(header::CONTENT_LENGTH, cached.len().to_string())
            .header(header::CACHE_CONTROL, "max-age=86400")
            .body(Body::from(cached))
            .map_err(|e| api_err(StatusCode::INTERNAL_SERVER_ERROR, "RESP_ERR", e.to_string()));
    }

    let (slot0, peer_ref) = resolve_peer_ref(&state, chat_id).await?;
    let msgs = slot0
        .express_client
        .get_messages_by_id(peer_ref, &[message_id])
        .await
        .map_err(|e| api_err(StatusCode::BAD_GATEWAY, "THUMB_FETCH_FAILED", e.to_string()))?;
    let msg = msgs.into_iter().flatten().next().ok_or_else(|| {
        api_err(
            StatusCode::NOT_FOUND,
            "MESSAGE_NOT_FOUND",
            "Message not found",
        )
    })?;

    let thumbs: Vec<PhotoSize> = match msg.media() {
        Some(Media::Photo(p)) => p.thumbs(),
        Some(Media::Document(d)) => d.thumbs(),
        Some(Media::Sticker(s)) => s.document.thumbs(),
        _ => Vec::new(),
    };
    if thumbs.is_empty() {
        return Err(api_err(
            StatusCode::NOT_FOUND,
            "NO_THUMBNAIL",
            "No thumbnail available",
        ));
    }

    // Prefer medium downloadable thumb ("m", "x", "s") or cached, fallback to stripped
    let mut downloadable: Vec<&PhotoSize> = thumbs
        .iter()
        .filter(|t| {
            matches!(
                t,
                PhotoSize::Size(_) | PhotoSize::Progressive(_) | PhotoSize::Cached(_)
            )
        })
        .collect();
    downloadable.sort_by_key(|t| t.size());

    let preferred = downloadable
        .iter()
        .find(|t| {
            let pt = t.photo_type();
            pt == "m" || pt == "x"
        })
        .copied()
        .or_else(|| downloadable.last().copied());

    let mut thumb_bytes = None;
    if let Some(pref) = preferred {
        thumb_bytes = download_photo_size_bytes(&slot0.express_client, pref).await;
    }
    if thumb_bytes.is_none() {
        for t in &thumbs {
            if let Some(data) = t.to_data() {
                if !data.is_empty() {
                    thumb_bytes = Some(data);
                    break;
                }
            }
        }
    }

    let bytes = thumb_bytes.ok_or_else(|| {
        api_err(
            StatusCode::NOT_FOUND,
            "THUMB_UNAVAILABLE",
            "Failed to load thumbnail",
        )
    })?;
    state.disk_cache.put_thumb(chat_id, message_id, &bytes);

    Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "image/jpeg")
        .header(header::CONTENT_LENGTH, bytes.len().to_string())
        .header(header::CACHE_CONTROL, "max-age=86400")
        .body(Body::from(bytes))
        .map_err(|e| api_err(StatusCode::INTERNAL_SERVER_ERROR, "RESP_ERR", e.to_string()))
}

#[derive(Deserialize)]
struct StreamUrlRequest {
    chat_id: i64,
    message_id: i32,
    filename: Option<String>,
}

async fn ensure_media_meta(
    state: &AppState,
    chat_id: i64,
    message_id: i32,
    override_filename: Option<&str>,
) -> Result<MediaStreamMeta, ApiError> {
    if let Some(mut existing) = state
        .stream_engine
        .get_media_meta(chat_id, message_id)
        .await
    {
        if let Some(name) = override_filename.filter(|s| !s.trim().is_empty()) {
            existing.filename = name.to_string();
        }
        return Ok(existing);
    }

    let (slot0, peer_ref) = resolve_peer_ref(state, chat_id).await?;
    let msgs = slot0
        .express_client
        .get_messages_by_id(peer_ref, &[message_id])
        .await
        .map_err(|e| {
            api_err(
                StatusCode::BAD_GATEWAY,
                "MESSAGE_FETCH_FAILED",
                e.to_string(),
            )
        })?;
    let msg = msgs.into_iter().flatten().next().ok_or_else(|| {
        api_err(
            StatusCode::NOT_FOUND,
            "MESSAGE_NOT_FOUND",
            "Message not found",
        )
    })?;

    let meta =
        extract_stream_meta_from_message(chat_id, &msg, override_filename).ok_or_else(|| {
            api_err(
                StatusCode::BAD_REQUEST,
                "NO_STREAMABLE_MEDIA",
                "Message contains no streamable media",
            )
        })?;
    state.stream_engine.put_media_meta(meta.clone()).await;
    Ok(meta)
}

async fn stream_url_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<StreamUrlRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let meta =
        ensure_media_meta(&state, req.chat_id, req.message_id, req.filename.as_deref()).await?;

    state
        .stream_engine
        .spawn_prewarm(Arc::clone(&state.pool), meta.clone());

    let port = state.bound_port.load(Ordering::Relaxed);
    let encoded_name = utf8_percent_encode(&meta.filename, FILENAME_ENCODE_SET).to_string();
    let url = format!(
        "http://127.0.0.1:{port}/stream/{}/{}/{}/{}",
        state.stream_token, meta.chat_id, meta.message_id, encoded_name
    );

    Ok(Json(serde_json::json!({
        "url": url,
        "size_bytes": meta.size_bytes,
        "mime_type": meta.mime_type,
    })))
}

async fn stream_proxy_handler(
    State(state): State<Arc<AppState>>,
    AxumPath((stream_token, chat_id, message_id, _filename)): AxumPath<(String, i64, i32, String)>,
    method: Method,
    req: Request,
) -> Response {
    if !constant_time_token_match(&state.stream_token, &stream_token) {
        return StatusCode::FORBIDDEN.into_response();
    }

    let meta = match ensure_media_meta(&state, chat_id, message_id, None).await {
        Ok(m) => m,
        Err((status, body)) => return (status, body).into_response(),
    };

    let range_hdr = req
        .headers()
        .get(header::RANGE)
        .and_then(|v| v.to_str().ok());

    let (status_code, start, end, is_partial) = match parse_http_range(range_hdr, meta.size_bytes) {
        RangeOutcome::Full { start, end, .. } => (StatusCode::OK, start, end, false),
        RangeOutcome::Partial { start, end, .. } => (StatusCode::PARTIAL_CONTENT, start, end, true),
        RangeOutcome::Unsatisfiable { content_range } => {
            return Response::builder()
                .status(StatusCode::RANGE_NOT_SATISFIABLE)
                .header(header::CONTENT_RANGE, content_range)
                .header(header::ACCEPT_RANGES, "bytes")
                .body(Body::empty())
                .unwrap_or_else(|_| StatusCode::RANGE_NOT_SATISFIABLE.into_response());
        }
    };

    let content_length = if meta.size_bytes == 0 {
        0
    } else {
        end.saturating_sub(start) + 1
    };

    let mut builder = Response::builder()
        .status(status_code)
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::CONTENT_TYPE, meta.mime_type.as_str())
        .header(header::CONTENT_LENGTH, content_length.to_string())
        .header(header::CACHE_CONTROL, "no-store");

    if is_partial {
        builder = builder.header(
            header::CONTENT_RANGE,
            format!("bytes {start}-{end}/{}", meta.size_bytes),
        );
    }

    if method == Method::HEAD || content_length == 0 {
        return builder
            .body(Body::empty())
            .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response());
    }

    let page_sz = CHUNK_PAGE_SIZE as u64;
    struct StreamCursor {
        cur: u64,
        end: u64,
        page_sz: u64,
        is_first: bool,
        state: Arc<AppState>,
        meta: MediaStreamMeta,
    }

    let cursor = StreamCursor {
        cur: start,
        end,
        page_sz,
        is_first: true,
        state: Arc::clone(&state),
        meta,
    };

    let byte_stream = futures::stream::try_unfold(cursor, |mut st| async move {
        if st.cur > st.end {
            return Ok::<Option<(Bytes, StreamCursor)>, std::io::Error>(None);
        }
        let page_offset = st.cur - (st.cur % st.page_sz);
        let page_bytes = st
            .state
            .stream_engine
            .fetch_page(&st.state.pool, &st.meta, page_offset as i64, st.is_first)
            .await
            .map_err(std::io::Error::other)?;

        if page_bytes.is_empty() {
            return Ok(None);
        }

        let in_page_start = (st.cur - page_offset) as usize;
        if in_page_start >= page_bytes.len() {
            return Ok(None);
        }
        let page_end_abs = page_offset + (page_bytes.len() as u64) - 1;
        let slice_end_abs = st.end.min(page_end_abs);
        let in_page_end = (slice_end_abs - page_offset + 1) as usize;

        let slice = page_bytes.slice(in_page_start..in_page_end);
        let next_cur = slice_end_abs + 1;
        st.cur = next_cur;
        st.is_first = false;

        if next_cur <= st.end {
            st.state.stream_engine.spawn_lookahead(
                Arc::clone(&st.state.pool),
                st.meta.clone(),
                (page_offset + st.page_sz) as i64,
            );
        }

        Ok(Some((slice, st)))
    });

    builder
        .body(Body::from_stream(byte_stream))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

#[derive(Deserialize)]
struct UploadStartRequest {
    chat_id: i64,
    file_path: String,
    filename: Option<String>,
    mime_type: Option<String>,
    caption: Option<String>,
}

async fn upload_start_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<UploadStartRequest>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let task_id = state
        .upload_engine
        .start_upload(
            Arc::clone(&state.pool),
            req.chat_id,
            req.file_path,
            req.filename.unwrap_or_default(),
            req.mime_type.unwrap_or_default(),
            req.caption.unwrap_or_default(),
        )
        .await
        .map_err(|e| api_err(StatusCode::BAD_REQUEST, "UPLOAD_START_FAILED", e))?;

    Ok(Json(serde_json::json!({ "task_id": task_id })))
}

async fn tasks_list_handler(State(state): State<Arc<AppState>>) -> Json<serde_json::Value> {
    let tasks = state.upload_engine.list_tasks().await;
    Json(serde_json::json!({ "tasks": tasks }))
}

async fn task_get_handler(
    State(state): State<Arc<AppState>>,
    AxumPath(task_id): AxumPath<String>,
) -> Result<Json<serde_json::Value>, ApiError> {
    let task = state
        .upload_engine
        .get_task(&task_id)
        .await
        .ok_or_else(|| api_err(StatusCode::NOT_FOUND, "TASK_NOT_FOUND", "Task not found"))?;
    Ok(Json(serde_json::to_value(task).unwrap_or_default()))
}

#[derive(Deserialize)]
struct CacheConfigRequest {
    max_mb: u64,
}

async fn cache_config_handler(
    State(state): State<Arc<AppState>>,
    Json(req): Json<CacheConfigRequest>,
) -> Json<serde_json::Value> {
    state.disk_cache.set_max_mb(req.max_mb);
    Json(serde_json::json!({
        "success": true,
        "disk_cache_max_mb": state.disk_cache.max_mb(),
        "disk_cache_bytes": state.disk_cache.current_bytes(),
    }))
}

async fn cache_clear_handler(State(state): State<Arc<AppState>>) -> Json<serde_json::Value> {
    let ram_freed = state.ram_cache.clear();
    let disk_freed = state.disk_cache.clear();
    Json(serde_json::json!({
        "freed_bytes": ram_freed.saturating_add(disk_freed),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cache::PageKey;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[test]
    fn test_constant_time_token_auth() {
        assert!(constant_time_token_match(
            "secret_token_123",
            "secret_token_123"
        ));
        assert!(!constant_time_token_match(
            "secret_token_123",
            "secret_token_124"
        ));
        assert!(!constant_time_token_match("secret_token_123", "short"));
        assert!(!constant_time_token_match("", ""));
    }

    async fn send_raw_http(port: u16, raw_req: &str) -> String {
        let mut stream = tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .unwrap();
        stream.write_all(raw_req.as_bytes()).await.unwrap();
        let mut buf = Vec::new();
        stream.read_to_end(&mut buf).await.unwrap();
        String::from_utf8_lossy(&buf).to_string()
    }

    #[tokio::test]
    async fn test_http_auth_and_range_stream_proxy() {
        let base = std::env::temp_dir().join(format!("tg_core_http_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let files_dir = base.join("files");
        let cache_dir = base.join("cache");
        let token = "test_core_token_64chars".to_string();

        let state = build_app_state(files_dir, cache_dir, 64, token.clone(), [0x11u8; 32]).unwrap();
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        state.bound_port.store(port, Ordering::Relaxed);

        // Seed stream metadata & RAM page so /stream works offline in test
        let payload = Bytes::from_static(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ");
        state
            .stream_engine
            .put_media_meta(MediaStreamMeta {
                chat_id: -1001234567,
                message_id: 42,
                dc_id: 5,
                doc_id: 9999,
                access_hash: 1111,
                file_reference: vec![1, 2, 3],
                size_bytes: payload.len() as u64,
                mime_type: "video/mp4".to_string(),
                filename: "sample.mp4".to_string(),
                is_photo: false,
                photo_thumb_size: String::new(),
            })
            .await;
        state.ram_cache.insert(
            PageKey {
                dc_id: 5,
                doc_id: 9999,
                offset: 0,
            },
            payload.clone(),
        );

        let stream_tok = state.stream_token.clone();
        let router = build_router(Arc::clone(&state));
        let srv = tokio::spawn(async move {
            let _ = axum::serve(listener, router).await;
        });

        // 1. Missing token -> 401
        let r_unauth = send_raw_http(
            port,
            "GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        )
        .await;
        assert!(r_unauth.starts_with("HTTP/1.1 401"));

        // 2. Valid token -> 200 with expected keys
        let r_health = send_raw_http(
            port,
            &format!(
                "GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Core-Token: {token}\r\nConnection: close\r\n\r\n"
            ),
        )
        .await;
        assert!(r_health.starts_with("HTTP/1.1 200"));
        assert!(r_health.contains("\"disk_cache_max_mb\":64"));
        assert!(r_health.contains("\"active_accounts\":0"));

        // 3. Invalid stream token -> 403
        let r_bad_stream = send_raw_http(
            port,
            "GET /stream/wrongtoken/-1001234567/42/sample.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
        )
        .await;
        assert!(r_bad_stream.starts_with("HTTP/1.1 403"));

        // 4. Valid stream token + Range bytes=10-19 -> 206 Partial Content
        let r_partial = send_raw_http(
            port,
            &format!(
                "GET /stream/{stream_tok}/-1001234567/42/sample.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=10-19\r\nConnection: close\r\n\r\n"
            ),
        )
        .await;
        assert!(r_partial.starts_with("HTTP/1.1 206"));
        assert!(r_partial
            .to_ascii_lowercase()
            .contains("content-range: bytes 10-19/36"));
        assert!(r_partial
            .to_ascii_lowercase()
            .contains("accept-ranges: bytes"));
        assert!(r_partial.ends_with("ABCDEFGHIJ"));

        // 5. HEAD request -> 206 with empty body
        let r_head = send_raw_http(
            port,
            &format!(
                "HEAD /stream/{stream_tok}/-1001234567/42/sample.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=0-4\r\nConnection: close\r\n\r\n"
            ),
        )
        .await;
        assert!(r_head.starts_with("HTTP/1.1 206"));
        assert!(r_head.to_ascii_lowercase().contains("content-length: 5"));
        assert!(r_head.ends_with("\r\n\r\n"));

        // 6. Out-of-bounds range -> 416
        let r_416 = send_raw_http(
            port,
            &format!(
                "GET /stream/{stream_tok}/-1001234567/42/sample.mp4 HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=999-\r\nConnection: close\r\n\r\n"
            ),
        )
        .await;
        assert!(r_416.starts_with("HTTP/1.1 416"));
        assert!(r_416
            .to_ascii_lowercase()
            .contains("content-range: bytes */36"));

        srv.abort();
        let _ = std::fs::remove_dir_all(&base);
    }

    #[tokio::test]
    async fn test_restore_corrupted_session_fails_closed() {
        let base =
            std::env::temp_dir().join(format!("tg_core_restore_fail_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let files_dir = base.join("files");
        let cache_dir = base.join("cache");
        let token = "test_core_token_64chars".to_string();

        let state = build_app_state(
            files_dir.clone(),
            cache_dir,
            64,
            token.clone(),
            [0x22u8; 32],
        )
        .unwrap();
        *state.api_config.write().await = Some(ApiConfig {
            api_id: 123456,
            api_hash: "0123456789abcdef0123456789abcdef".to_string(),
        });

        // Write a malformed/tampered TGS1 session file for slot 0
        let slot0_path = session_file_path(&files_dir, 0);
        std::fs::write(&slot0_path, b"TGS10123456789abtamperedciphertextandtagdata").unwrap();

        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let router = build_router(Arc::clone(&state));
        let srv = tokio::spawn(async move {
            let _ = axum::serve(listener, router).await;
        });

        let body = r#"{"slot":0}"#;
        let req = format!(
            "POST /v1/accounts/restore HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Core-Token: {token}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        let resp = send_raw_http(port, &req).await;
        assert!(resp.starts_with("HTTP/1.1 500"));
        assert!(resp.contains("SESSION_READ_ERROR"));

        srv.abort();
        let _ = std::fs::remove_dir_all(&base);
    }
}
