use bytes::Bytes;
use grammers_client::Client;
use grammers_session::types::PeerId;
use grammers_session::Session;
use grammers_tl_types as tl;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use tokio::sync::{watch, Mutex, RwLock, Semaphore};

use crate::cache::{DiskLruCache, PageKey, RamRingCache, CHUNK_PAGE_SIZE};
use crate::safety::{extract_flood_wait_secs, AntiBanPacer};
use crate::session::{MultiAccountPool, MAX_SLOTS};

#[derive(Clone, Debug)]
pub struct MediaStreamMeta {
    pub chat_id: i64,
    pub message_id: i32,
    pub dc_id: i32,
    pub doc_id: i64,
    pub access_hash: i64,
    pub file_reference: Vec<u8>,
    pub size_bytes: u64,
    pub mime_type: String,
    pub filename: String,
    pub is_photo: bool,
    pub photo_thumb_size: String,
}

type AuthedDcKey = (usize, i32);
type RefreshLockMap = HashMap<(i64, i32), Arc<Mutex<()>>>;
type PageFetchWatch = watch::Receiver<Option<Result<Bytes, String>>>;

pub struct StreamEngine {
    pub ram_cache: Arc<RamRingCache>,
    pub disk_cache: Arc<DiskLruCache>,
    pub pacer: Arc<AntiBanPacer>,
    authed_dcs: RwLock<HashSet<AuthedDcKey>>,
    auth_locks: RwLock<HashMap<AuthedDcKey, Arc<Mutex<()>>>>,
    media_meta: RwLock<HashMap<(i64, i32), MediaStreamMeta>>,
    refresh_locks: RwLock<RefreshLockMap>,
    in_flight: Mutex<HashMap<PageKey, PageFetchWatch>>,
    bulk_semaphore: Arc<Semaphore>,
    prefetch_semaphore: Arc<Semaphore>,
    slot_rr: AtomicUsize,
}

impl StreamEngine {
    pub fn new(
        ram_cache: Arc<RamRingCache>,
        disk_cache: Arc<DiskLruCache>,
        pacer: Arc<AntiBanPacer>,
    ) -> Self {
        Self {
            ram_cache,
            disk_cache,
            pacer,
            authed_dcs: RwLock::new(HashSet::new()),
            auth_locks: RwLock::new(HashMap::new()),
            media_meta: RwLock::new(HashMap::new()),
            refresh_locks: RwLock::new(HashMap::new()),
            in_flight: Mutex::new(HashMap::new()),
            bulk_semaphore: Arc::new(Semaphore::new(16)),
            prefetch_semaphore: Arc::new(Semaphore::new(4)),
            slot_rr: AtomicUsize::new(0),
        }
    }

    pub async fn put_media_meta(&self, meta: MediaStreamMeta) {
        let mut map = self.media_meta.write().await;
        if map.len() > 1024 {
            map.clear();
        }
        map.insert((meta.chat_id, meta.message_id), meta);
    }

    pub async fn get_media_meta(&self, chat_id: i64, message_id: i32) -> Option<MediaStreamMeta> {
        self.media_meta
            .read()
            .await
            .get(&(chat_id, message_id))
            .cloned()
    }

    pub async fn clear_authed_dcs_for_slot(&self, slot: usize) {
        let mut set = self.authed_dcs.write().await;
        set.retain(|(s, _)| *s != slot);
    }

    async fn get_auth_lock(&self, key: AuthedDcKey) -> Arc<Mutex<()>> {
        {
            let map = self.auth_locks.read().await;
            if let Some(lock) = map.get(&key) {
                return Arc::clone(lock);
            }
        }
        let mut map = self.auth_locks.write().await;
        Arc::clone(map.entry(key).or_insert_with(|| Arc::new(Mutex::new(()))))
    }

    async fn get_refresh_lock(&self, key: (i64, i32)) -> Arc<Mutex<()>> {
        {
            let map = self.refresh_locks.read().await;
            if let Some(lock) = map.get(&key) {
                return Arc::clone(lock);
            }
        }
        let mut map = self.refresh_locks.write().await;
        if map.len() > 256 {
            map.clear();
        }
        Arc::clone(map.entry(key).or_insert_with(|| Arc::new(Mutex::new(()))))
    }

    async fn ensure_dc_authed(
        &self,
        client: &Client,
        slot: usize,
        dc_id: i32,
        home_dc: i32,
    ) -> Result<(), String> {
        if dc_id == home_dc {
            return Ok(());
        }
        let key = (slot, dc_id);
        if self.authed_dcs.read().await.contains(&key) {
            return Ok(());
        }
        let lock = self.get_auth_lock(key).await;
        let _guard = lock.lock().await;
        if self.authed_dcs.read().await.contains(&key) {
            return Ok(());
        }

        for attempt in 0..2 {
            let exp = tl::functions::auth::ExportAuthorization { dc_id };
            let res =
                match tokio::time::timeout(std::time::Duration::from_secs(12), client.invoke(&exp))
                    .await
                {
                    Ok(Ok(r)) => r,
                    Ok(Err(e)) => {
                        let err_str = format!("{e:?}");
                        if err_str.contains("DC_ID_INVALID") {
                            self.authed_dcs.write().await.insert(key);
                            return Ok(());
                        }
                        if let Some(secs) = extract_flood_wait_secs(&err_str) {
                            self.pacer.report_flood_wait(slot, secs).await;
                        }
                        return Err(format!("ExportAuthorization error: {err_str}"));
                    }
                    Err(_) => return Err("ExportAuthorization timed out".to_string()),
                };

            match res {
                tl::enums::auth::ExportedAuthorization::Authorization(auth) => {
                    let imp = tl::functions::auth::ImportAuthorization {
                        id: auth.id,
                        bytes: auth.bytes,
                    };
                    match tokio::time::timeout(
                        std::time::Duration::from_secs(12),
                        client.invoke_in_dc(dc_id, &imp),
                    )
                    .await
                    {
                        Ok(Ok(_)) => {
                            self.authed_dcs.write().await.insert(key);
                            return Ok(());
                        }
                        Ok(Err(e)) => {
                            let err_str = format!("{e:?}");
                            if err_str.contains("DC_ID_INVALID") {
                                self.authed_dcs.write().await.insert(key);
                                return Ok(());
                            }
                            if err_str.contains("AUTH_BYTES_INVALID") && attempt == 0 {
                                tokio::time::sleep(std::time::Duration::from_millis(75)).await;
                                continue;
                            }
                            return Err(format!("ImportAuthorization error: {err_str}"));
                        }
                        Err(_) => return Err("ImportAuthorization timed out".to_string()),
                    }
                }
            }
        }
        Err("ImportAuthorization failed after retry".to_string())
    }

    pub async fn fetch_page(
        self: &Arc<Self>,
        pool: &Arc<MultiAccountPool>,
        meta: &MediaStreamMeta,
        page_offset: i64,
        is_express: bool,
    ) -> Result<Bytes, String> {
        let key = PageKey {
            dc_id: meta.dc_id,
            doc_id: meta.doc_id,
            offset: page_offset,
        };

        if let Some(bytes) = self.ram_cache.get(&key) {
            self.pacer.record_delivered_bytes(bytes.len());
            return Ok(bytes);
        }

        if let Some(bytes) = self
            .disk_cache
            .get_chunk(meta.dc_id, meta.doc_id, page_offset)
        {
            self.ram_cache.insert(key, bytes.clone());
            self.pacer.record_delivered_bytes(bytes.len());
            return Ok(bytes);
        }

        // Single-flight deduplication for concurrent requests to the same page
        let (tx, mut rx) = {
            let mut map = self.in_flight.lock().await;
            if let Some(existing) = map.get(&key) {
                let mut existing_rx = existing.clone();
                drop(map);
                loop {
                    if let Some(res) = existing_rx.borrow().clone() {
                        return res;
                    }
                    if existing_rx.changed().await.is_err() {
                        return Err("in-flight page fetch dropped".to_string());
                    }
                }
            }
            let (tx, rx) = watch::channel(None);
            map.insert(key, rx.clone());
            (tx, rx)
        };

        let result = self
            .fetch_page_from_telegram(pool, meta, page_offset, is_express)
            .await;

        if let Ok(ref data) = result {
            self.ram_cache.insert(key, data.clone());
            self.disk_cache
                .put_chunk(meta.dc_id, meta.doc_id, page_offset, data);
        }

        let _ = tx.send(Some(result.clone()));
        self.in_flight.lock().await.remove(&key);
        let _ = &mut rx;
        result
    }

    async fn fetch_page_from_telegram(
        &self,
        pool: &Arc<MultiAccountPool>,
        meta: &MediaStreamMeta,
        page_offset: i64,
        is_express: bool,
    ) -> Result<Bytes, String> {
        let authorized = pool.authorized_slot_indices().await;
        if authorized.is_empty() {
            return Err("No authorized Telegram accounts".to_string());
        }

        let mut candidates = Vec::with_capacity(MAX_SLOTS);
        for slot in &authorized {
            if !pool.is_chat_inaccessible(*slot, meta.chat_id).await {
                candidates.push(*slot);
            }
        }
        if candidates.is_empty() {
            candidates = authorized;
        }

        // Rotate start slot via round-robin across healthy candidates
        let rr_idx = self.slot_rr.fetch_add(1, Ordering::Relaxed);
        let mut ordered = Vec::with_capacity(candidates.len());
        for i in 0..candidates.len() {
            let s = candidates[(rr_idx + i) % candidates.len()];
            if !self.pacer.is_cooling(s).await {
                ordered.push(s);
            }
        }
        // Append cooling slots as fallback so we don't fail if all are briefly cooling
        for s in candidates {
            if !ordered.contains(&s) {
                ordered.push(s);
            }
        }

        let mut current_meta = meta.clone();
        let mut last_err = String::from("No accounts succeeded");

        for attempt in 0..ordered.len().max(1) {
            let slot = ordered[attempt % ordered.len()];
            let Some(slot_entry) = pool.get_slot(slot).await else {
                continue;
            };

            self.pacer
                .wait_for_slot(slot, CHUNK_PAGE_SIZE, is_express)
                .await;

            let _permit = if !is_express {
                Some(
                    self.bulk_semaphore
                        .acquire()
                        .await
                        .map_err(|e| e.to_string())?,
                )
            } else {
                None
            };

            let client = if is_express {
                slot_entry.express_client.clone()
            } else {
                slot_entry.next_bulk_client()
            };

            let home_dc = slot_entry
                .session
                .home_dc_id()
                .unwrap_or(current_meta.dc_id);
            if let Err(e) = self
                .ensure_dc_authed(&client, slot, current_meta.dc_id, home_dc)
                .await
            {
                last_err = e;
                continue;
            }

            let location = if current_meta.is_photo {
                tl::enums::InputFileLocation::InputPhotoFileLocation(
                    tl::types::InputPhotoFileLocation {
                        id: current_meta.doc_id,
                        access_hash: current_meta.access_hash,
                        file_reference: current_meta.file_reference.clone(),
                        thumb_size: current_meta.photo_thumb_size.clone(),
                    },
                )
            } else {
                tl::enums::InputFileLocation::InputDocumentFileLocation(
                    tl::types::InputDocumentFileLocation {
                        id: current_meta.doc_id,
                        access_hash: current_meta.access_hash,
                        file_reference: current_meta.file_reference.clone(),
                        thumb_size: String::new(),
                    },
                )
            };

            let req = tl::functions::upload::GetFile {
                precise: true,
                cdn_supported: false,
                location,
                offset: page_offset,
                limit: CHUNK_PAGE_SIZE as i32,
            };

            let timeout_secs = if is_express { 12 } else { 20 };
            let res = tokio::time::timeout(
                std::time::Duration::from_secs(timeout_secs),
                client.invoke_in_dc(current_meta.dc_id, &req),
            )
            .await;

            match res {
                Ok(Ok(tl::enums::upload::File::File(f))) => {
                    self.pacer.report_success(slot, f.bytes.len()).await;
                    return Ok(Bytes::from(f.bytes));
                }
                Ok(Ok(tl::enums::upload::File::CdnRedirect(_))) => {
                    return Err("CDN redirects unsupported".to_string());
                }
                Ok(Err(e)) => {
                    let err_str = format!("{e:?}");
                    if err_str.contains("AUTH_KEY_UNREGISTERED") {
                        self.authed_dcs
                            .write()
                            .await
                            .remove(&(slot, current_meta.dc_id));
                        if self
                            .ensure_dc_authed(&client, slot, current_meta.dc_id, home_dc)
                            .await
                            .is_ok()
                        {
                            if let Ok(Ok(tl::enums::upload::File::File(f))) = tokio::time::timeout(
                                std::time::Duration::from_secs(timeout_secs),
                                client.invoke_in_dc(current_meta.dc_id, &req),
                            )
                            .await
                            {
                                self.pacer.report_success(slot, f.bytes.len()).await;
                                return Ok(Bytes::from(f.bytes));
                            }
                        }
                        last_err = err_str;
                    } else if err_str.contains("FILE_REFERENCE_EXPIRED") {
                        if let Ok(refreshed) = self
                            .refresh_file_reference(
                                pool,
                                current_meta.chat_id,
                                current_meta.message_id,
                            )
                            .await
                        {
                            current_meta = refreshed;
                            // Retry same slot with fresh file_reference
                            let retry_loc = if current_meta.is_photo {
                                tl::enums::InputFileLocation::InputPhotoFileLocation(
                                    tl::types::InputPhotoFileLocation {
                                        id: current_meta.doc_id,
                                        access_hash: current_meta.access_hash,
                                        file_reference: current_meta.file_reference.clone(),
                                        thumb_size: current_meta.photo_thumb_size.clone(),
                                    },
                                )
                            } else {
                                tl::enums::InputFileLocation::InputDocumentFileLocation(
                                    tl::types::InputDocumentFileLocation {
                                        id: current_meta.doc_id,
                                        access_hash: current_meta.access_hash,
                                        file_reference: current_meta.file_reference.clone(),
                                        thumb_size: String::new(),
                                    },
                                )
                            };
                            let retry_req = tl::functions::upload::GetFile {
                                precise: true,
                                cdn_supported: false,
                                location: retry_loc,
                                offset: page_offset,
                                limit: CHUNK_PAGE_SIZE as i32,
                            };
                            if let Ok(Ok(tl::enums::upload::File::File(f))) = tokio::time::timeout(
                                std::time::Duration::from_secs(timeout_secs),
                                client.invoke_in_dc(current_meta.dc_id, &retry_req),
                            )
                            .await
                            {
                                self.pacer.report_success(slot, f.bytes.len()).await;
                                return Ok(Bytes::from(f.bytes));
                            }
                        }
                        last_err = err_str;
                    } else if let Some(wait_secs) = extract_flood_wait_secs(&err_str) {
                        self.pacer.report_flood_wait(slot, wait_secs).await;
                        last_err = format!("FLOOD_WAIT_{wait_secs}: {err_str}");
                    } else if slot > 0
                        && (err_str.contains("CHANNEL_PRIVATE")
                            || err_str.contains("CHAT_ID_INVALID")
                            || err_str.contains("PEER_ID_INVALID")
                            || err_str.contains("MSG_ID_INVALID")
                            || err_str.contains("LOCATION_INVALID")
                            || err_str.contains("FILE_ID_INVALID"))
                    {
                        pool.mark_chat_inaccessible(slot, current_meta.chat_id)
                            .await;
                        last_err = err_str;
                    } else {
                        last_err = err_str;
                    }
                }
                Err(_) => {
                    last_err = format!("GetFile timeout on slot {slot}");
                }
            }
        }

        Err(last_err)
    }

    pub async fn refresh_file_reference(
        &self,
        pool: &Arc<MultiAccountPool>,
        chat_id: i64,
        message_id: i32,
    ) -> Result<MediaStreamMeta, String> {
        let lock = self.get_refresh_lock((chat_id, message_id)).await;
        let _guard = lock.lock().await;

        let slot0 = pool
            .primary_slot()
            .await
            .ok_or_else(|| "Primary account not connected".to_string())?;
        let peer_id = PeerId::from_bot_api_dialog_id(chat_id)
            .ok_or_else(|| format!("Invalid chat_id: {chat_id}"))?;
        let peer_ref = slot0
            .session
            .peer_ref(peer_id)
            .await
            .map_err(|e| e.to_string())?
            .unwrap_or_else(|| peer_id.to_ambient_ref());
        let msgs = slot0
            .express_client
            .get_messages_by_id(peer_ref, &[message_id])
            .await
            .map_err(|e| format!("Failed to refresh message: {e}"))?;
        let msg = msgs
            .into_iter()
            .flatten()
            .next()
            .ok_or_else(|| "Message not found".to_string())?;

        let meta = extract_stream_meta_from_message(chat_id, &msg, None)
            .ok_or_else(|| "Message has no streamable media".to_string())?;
        self.put_media_meta(meta.clone()).await;
        Ok(meta)
    }

    pub fn spawn_prewarm(self: &Arc<Self>, pool: Arc<MultiAccountPool>, meta: MediaStreamMeta) {
        if meta.size_bytes == 0 {
            return;
        }
        let engine_head = Arc::clone(self);
        let pool_head = Arc::clone(&pool);
        let meta_head = meta.clone();
        tokio::spawn(async move {
            let _ = engine_head
                .fetch_page(&pool_head, &meta_head, 0, true)
                .await;
        });

        let page_sz = CHUNK_PAGE_SIZE as u64;
        if meta.size_bytes > page_sz {
            let raw_tail = meta.size_bytes.saturating_sub(page_sz);
            let tail_offset = (raw_tail - (raw_tail % page_sz)) as i64;
            if tail_offset > 0 {
                let engine_tail = Arc::clone(self);
                tokio::spawn(async move {
                    let _ = engine_tail
                        .fetch_page(&pool, &meta, tail_offset, true)
                        .await;
                });
            }
        }
    }

    pub fn spawn_lookahead(
        self: &Arc<Self>,
        pool: Arc<MultiAccountPool>,
        meta: MediaStreamMeta,
        next_page_offset: i64,
    ) {
        let page_sz = CHUNK_PAGE_SIZE as i64;
        for step in 0..2i64 {
            let off = next_page_offset + step * page_sz;
            if off < 0 || (off as u64) >= meta.size_bytes {
                break;
            }
            let key = PageKey {
                dc_id: meta.dc_id,
                doc_id: meta.doc_id,
                offset: off,
            };
            if self.ram_cache.get(&key).is_some() {
                continue;
            }
            let engine = Arc::clone(self);
            let pool_ref = Arc::clone(&pool);
            let meta_ref = meta.clone();
            tokio::spawn(async move {
                let Ok(_permit) = engine.prefetch_semaphore.acquire().await else {
                    return;
                };
                let _ = engine.fetch_page(&pool_ref, &meta_ref, off, false).await;
            });
        }
    }
}

pub fn extract_stream_meta_from_message(
    chat_id: i64,
    msg: &grammers_client::message::Message,
    override_filename: Option<&str>,
) -> Option<MediaStreamMeta> {
    use grammers_client::media::Media;
    let media = msg.media()?;
    match media {
        Media::Document(doc) => match doc.raw.document.as_ref()? {
            tl::enums::Document::Document(d) => {
                let fname = override_filename
                    .filter(|s| !s.trim().is_empty())
                    .map(|s| s.to_string())
                    .or_else(|| doc.name().filter(|n| !n.is_empty()).map(|n| n.to_string()))
                    .unwrap_or_else(|| format!("file_{}.bin", d.id));
                Some(MediaStreamMeta {
                    chat_id,
                    message_id: msg.id(),
                    dc_id: d.dc_id,
                    doc_id: d.id,
                    access_hash: d.access_hash,
                    file_reference: d.file_reference.clone(),
                    size_bytes: d.size.max(0) as u64,
                    mime_type: if d.mime_type.is_empty() {
                        "application/octet-stream".to_string()
                    } else {
                        d.mime_type.clone()
                    },
                    filename: fname,
                    is_photo: false,
                    photo_thumb_size: String::new(),
                })
            }
            tl::enums::Document::Empty(_) => None,
        },
        Media::Sticker(st) => match st.document.raw.document.as_ref()? {
            tl::enums::Document::Document(d) => {
                let fname = override_filename
                    .filter(|s| !s.trim().is_empty())
                    .map(|s| s.to_string())
                    .or_else(|| st.document.name().map(|n| n.to_string()))
                    .unwrap_or_else(|| format!("sticker_{}.webp", d.id));
                Some(MediaStreamMeta {
                    chat_id,
                    message_id: msg.id(),
                    dc_id: d.dc_id,
                    doc_id: d.id,
                    access_hash: d.access_hash,
                    file_reference: d.file_reference.clone(),
                    size_bytes: d.size.max(0) as u64,
                    mime_type: if d.mime_type.is_empty() {
                        "image/webp".to_string()
                    } else {
                        d.mime_type.clone()
                    },
                    filename: fname,
                    is_photo: false,
                    photo_thumb_size: String::new(),
                })
            }
            tl::enums::Document::Empty(_) => None,
        },
        Media::Photo(photo) => {
            let best_thumb = photo.thumbs().into_iter().max_by_key(|t| t.size());
            let thumb_type = best_thumb
                .as_ref()
                .map(|t| t.photo_type())
                .unwrap_or_else(|| "w".to_string());
            let size = best_thumb.map(|t| t.size() as u64).unwrap_or(0);
            match photo.raw.photo.as_ref()? {
                tl::enums::Photo::Photo(p) => Some(MediaStreamMeta {
                    chat_id,
                    message_id: msg.id(),
                    dc_id: p.dc_id,
                    doc_id: p.id,
                    access_hash: p.access_hash,
                    file_reference: p.file_reference.clone(),
                    size_bytes: size,
                    mime_type: "image/jpeg".to_string(),
                    filename: override_filename
                        .filter(|s| !s.trim().is_empty())
                        .map(|s| s.to_string())
                        .unwrap_or_else(|| format!("photo_{}.jpg", p.id)),
                    is_photo: true,
                    photo_thumb_size: thumb_type,
                }),
                tl::enums::Photo::Empty(_) => None,
            }
        }
        _ => None,
    }
}
