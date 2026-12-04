use grammers_client::media::{Attribute, Uploaded};
use grammers_client::message::InputMessage;
use grammers_client::Client;
use grammers_session::types::PeerId;
use grammers_session::Session;
use grammers_tl_types as tl;
use serde::Serialize;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use tokio::sync::{Mutex, RwLock, Semaphore};

use crate::cache::CHUNK_PAGE_SIZE;
use crate::safety::{extract_flood_wait_secs, AntiBanPacer};
use crate::session::MultiAccountPool;

const BIG_FILE_THRESHOLD: u64 = 10 * 1024 * 1024;
const UPLOAD_WORKERS: usize = 4;

#[derive(Clone, Debug, Serialize)]
pub struct TaskSnapshot {
    pub task_id: String,
    pub kind: String,
    pub status: String,
    pub progress_bytes: u64,
    pub total_bytes: u64,
    pub speed_bps: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

struct TaskEntry {
    task_id: String,
    kind: String,
    status: RwLock<String>,
    progress_bytes: AtomicU64,
    total_bytes: u64,
    speed_bps: AtomicU64,
    error: RwLock<Option<String>>,
    started_at: Instant,
}

impl TaskEntry {
    async fn snapshot(&self) -> TaskSnapshot {
        let status = self.status.read().await.clone();
        let error = self.error.read().await.clone();
        TaskSnapshot {
            task_id: self.task_id.clone(),
            kind: self.kind.clone(),
            status,
            progress_bytes: self.progress_bytes.load(Ordering::Relaxed),
            total_bytes: self.total_bytes,
            speed_bps: self.speed_bps.load(Ordering::Relaxed),
            error,
        }
    }
}

pub struct UploadEngine {
    pacer: Arc<AntiBanPacer>,
    upload_semaphore: Arc<Semaphore>,
    tasks: RwLock<HashMap<String, Arc<TaskEntry>>>,
    task_order: RwLock<Vec<String>>,
}

impl UploadEngine {
    pub fn new(pacer: Arc<AntiBanPacer>, max_concurrent_parts: usize) -> Self {
        Self {
            pacer,
            upload_semaphore: Arc::new(Semaphore::new(max_concurrent_parts.max(1))),
            tasks: RwLock::new(HashMap::new()),
            task_order: RwLock::new(Vec::new()),
        }
    }

    pub async fn list_tasks(&self) -> Vec<TaskSnapshot> {
        let entries: Vec<Arc<TaskEntry>> = {
            let order = self.task_order.read().await;
            let map = self.tasks.read().await;
            order
                .iter()
                .rev()
                .filter_map(|id| map.get(id).cloned())
                .collect()
        };
        let mut out = Vec::with_capacity(entries.len());
        for e in entries {
            out.push(e.snapshot().await);
        }
        out
    }

    pub async fn get_task(&self, task_id: &str) -> Option<TaskSnapshot> {
        let entry = self.tasks.read().await.get(task_id).cloned()?;
        Some(entry.snapshot().await)
    }

    pub async fn start_upload(
        self: &Arc<Self>,
        pool: Arc<MultiAccountPool>,
        chat_id: i64,
        file_path: String,
        filename: String,
        mime_type: String,
        caption: String,
    ) -> Result<String, String> {
        let path = PathBuf::from(&file_path);
        let meta = tokio::fs::metadata(&path)
            .await
            .map_err(|e| format!("Cannot read upload file {file_path}: {e}"))?;
        if !meta.is_file() {
            return Err("Upload path is not a file".to_string());
        }
        let total_bytes = meta.len();
        if total_bytes == 0 {
            return Err("Cannot upload empty file (0 bytes)".to_string());
        }

        let _primary = pool
            .primary_slot()
            .await
            .ok_or_else(|| "Primary account not connected".to_string())?;

        let task_id = random_hex_id(12);
        let entry = Arc::new(TaskEntry {
            task_id: task_id.clone(),
            kind: "upload".to_string(),
            status: RwLock::new("queued".to_string()),
            progress_bytes: AtomicU64::new(0),
            total_bytes,
            speed_bps: AtomicU64::new(0),
            error: RwLock::new(None),
            started_at: Instant::now(),
        });

        {
            let mut map = self.tasks.write().await;
            let mut order = self.task_order.write().await;
            if order.len() >= 100 {
                let oldest = order.remove(0);
                map.remove(&oldest);
            }
            order.push(task_id.clone());
            map.insert(task_id.clone(), Arc::clone(&entry));
        }

        let engine = Arc::clone(self);
        tokio::spawn(async move {
            *entry.status.write().await = "running".to_string();
            match engine
                .run_upload_job(
                    pool,
                    Arc::clone(&entry),
                    chat_id,
                    path,
                    filename,
                    mime_type,
                    caption,
                    total_bytes,
                )
                .await
            {
                Ok(()) => {
                    *entry.status.write().await = "completed".to_string();
                }
                Err(e) => {
                    *entry.error.write().await = Some(e);
                    *entry.status.write().await = "failed".to_string();
                }
            }
        });

        Ok(task_id)
    }

    #[allow(clippy::too_many_arguments)]
    async fn run_upload_job(
        &self,
        pool: Arc<MultiAccountPool>,
        entry: Arc<TaskEntry>,
        chat_id: i64,
        path: PathBuf,
        filename: String,
        mime_type: String,
        caption: String,
        total_bytes: u64,
    ) -> Result<(), String> {
        let slot0 = pool
            .primary_slot()
            .await
            .ok_or_else(|| "Primary account disconnected".to_string())?;

        let peer_id = PeerId::from_bot_api_dialog_id(chat_id)
            .ok_or_else(|| format!("Invalid chat_id: {chat_id}"))?;
        let peer_ref = slot0
            .session
            .peer_ref(peer_id)
            .await
            .map_err(|e| e.to_string())?
            .unwrap_or_else(|| peer_id.to_ambient_ref());

        let file_id = random_i64();
        let part_size = CHUNK_PAGE_SIZE as u64;
        let total_parts = total_bytes.div_ceil(part_size) as i32;
        let is_big = total_bytes > BIG_FILE_THRESHOLD;

        let clean_name = if filename.trim().is_empty() {
            path.file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("upload.bin")
                .to_string()
        } else {
            filename
        };

        let uploaded = if is_big {
            let file = tokio::fs::File::open(&path)
                .await
                .map_err(|e| format!("open file: {e}"))?;
            let reader = Arc::new(Mutex::new((file, 0i32)));
            let mut workers = Vec::with_capacity(UPLOAD_WORKERS);

            for _ in 0..UPLOAD_WORKERS {
                let reader_ref = Arc::clone(&reader);
                let slot_ref = Arc::clone(&slot0);
                let entry_ref = Arc::clone(&entry);
                let pacer_ref = Arc::clone(&self.pacer);
                let sem_ref = Arc::clone(&self.upload_semaphore);

                workers.push(tokio::spawn(async move {
                    loop {
                        let (part_idx, chunk) = {
                            let mut guard = reader_ref.lock().await;
                            let idx = guard.1;
                            if idx >= total_parts {
                                break;
                            }
                            let offset = (idx as u64) * part_size;
                            guard.1 += 1;
                            guard
                                .0
                                .seek(std::io::SeekFrom::Start(offset))
                                .await
                                .map_err(|e| format!("seek upload file: {e}"))?;
                            let to_read = (total_bytes - offset).min(part_size) as usize;
                            let mut buf = vec![0u8; to_read];
                            guard
                                .0
                                .read_exact(&mut buf)
                                .await
                                .map_err(|e| format!("read upload file: {e}"))?;
                            (idx, buf)
                        };

                        let client = slot_ref.next_bulk_client();
                        upload_part_with_retry(
                            &client,
                            &pacer_ref,
                            &sem_ref,
                            0,
                            file_id,
                            part_idx,
                            total_parts,
                            chunk,
                            true,
                            &entry_ref,
                        )
                        .await?;
                    }
                    Ok::<(), String>(())
                }));
            }

            for w in workers {
                w.await.map_err(|e| format!("upload worker panic: {e}"))??;
            }

            Uploaded::from_raw(
                tl::types::InputFileBig {
                    id: file_id,
                    parts: total_parts,
                    name: clean_name.clone(),
                }
                .into(),
            )
        } else {
            let mut file = tokio::fs::File::open(&path)
                .await
                .map_err(|e| format!("open file: {e}"))?;
            let mut md5 = md5::Context::new();

            for part_idx in 0..total_parts {
                let offset = (part_idx as u64) * part_size;
                let to_read = (total_bytes - offset).min(part_size) as usize;
                let mut buf = vec![0u8; to_read];
                file.read_exact(&mut buf)
                    .await
                    .map_err(|e| format!("read upload file: {e}"))?;
                md5.consume(&buf);

                upload_part_with_retry(
                    &slot0.express_client,
                    &self.pacer,
                    &self.upload_semaphore,
                    0,
                    file_id,
                    part_idx,
                    total_parts,
                    buf,
                    false,
                    &entry,
                )
                .await?;
            }

            Uploaded::from_raw(
                tl::types::InputFile {
                    id: file_id,
                    parts: total_parts,
                    name: clean_name.clone(),
                    md5_checksum: format!("{:x}", md5.finalize()),
                }
                .into(),
            )
        };

        let mut msg = InputMessage::new().text(caption);
        if !mime_type.trim().is_empty() {
            msg = msg.mime_type(mime_type.trim());
        }
        let mime_lower = mime_type.to_ascii_lowercase();
        let name_lower = clean_name.to_ascii_lowercase();
        if mime_lower.starts_with("video/")
            || name_lower.ends_with(".mp4")
            || name_lower.ends_with(".mkv")
            || name_lower.ends_with(".mov")
            || name_lower.ends_with(".webm")
        {
            msg = msg.document(uploaded).attribute(Attribute::Video {
                round_message: false,
                supports_streaming: true,
                duration: Duration::ZERO,
                w: 0,
                h: 0,
            });
        } else if mime_lower.starts_with("image/")
            && !mime_lower.contains("gif")
            && !mime_lower.contains("svg")
            && !is_big
        {
            msg = msg.photo(uploaded);
        } else {
            msg = msg.file(uploaded);
        }

        slot0
            .express_client
            .send_message(peer_ref, msg)
            .await
            .map_err(|e| format!("send uploaded media: {e}"))?;

        Ok(())
    }
}

#[allow(clippy::too_many_arguments)]
async fn upload_part_with_retry(
    client: &Client,
    pacer: &AntiBanPacer,
    semaphore: &Semaphore,
    slot: usize,
    file_id: i64,
    file_part: i32,
    file_total_parts: i32,
    bytes: Vec<u8>,
    is_big: bool,
    entry: &TaskEntry,
) -> Result<(), String> {
    let bytes_len = bytes.len();
    for attempt in 0..4 {
        pacer.wait_for_slot(slot, bytes_len, false).await;
        let _permit = semaphore.acquire().await.map_err(|e| e.to_string())?;

        let invoke_res = if is_big {
            let req = tl::functions::upload::SaveBigFilePart {
                file_id,
                file_part,
                file_total_parts,
                bytes: bytes.clone(),
            };
            tokio::time::timeout(Duration::from_secs(25), client.invoke(&req)).await
        } else {
            let req = tl::functions::upload::SaveFilePart {
                file_id,
                file_part,
                bytes: bytes.clone(),
            };
            tokio::time::timeout(Duration::from_secs(25), client.invoke(&req)).await
        };

        match invoke_res {
            Ok(Ok(true)) => {
                pacer.report_success(slot, bytes_len).await;
                let done = entry
                    .progress_bytes
                    .fetch_add(bytes_len as u64, Ordering::Relaxed)
                    + bytes_len as u64;
                let elapsed = entry.started_at.elapsed().as_secs_f64().max(0.05);
                entry
                    .speed_bps
                    .store((done as f64 / elapsed) as u64, Ordering::Relaxed);
                return Ok(());
            }
            Ok(Ok(false)) => {
                if attempt == 3 {
                    return Err("Telegram rejected uploaded file part".to_string());
                }
            }
            Ok(Err(e)) => {
                let err_str = format!("{e:?}");
                if let Some(wait_secs) = extract_flood_wait_secs(&err_str) {
                    pacer.report_flood_wait(slot, wait_secs).await;
                    if attempt == 3 {
                        return Err(format!("FLOOD_WAIT_{wait_secs}: {err_str}"));
                    }
                    continue;
                }
                if attempt == 3 {
                    return Err(format!("SaveFilePart error: {err_str}"));
                }
            }
            Err(_) => {
                if attempt == 3 {
                    return Err("SaveFilePart timed out after 25s".to_string());
                }
            }
        }
        tokio::time::sleep(Duration::from_millis(250 * (attempt as u64 + 1))).await;
    }
    Err("Upload part failed".to_string())
}

pub fn random_hex_id(bytes_len: usize) -> String {
    let mut buf = vec![0u8; bytes_len];
    if getrandom::fill(&mut buf).is_err() {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(1);
        return format!("{nanos:016x}");
    }
    let mut s = String::with_capacity(bytes_len * 2);
    for b in buf {
        use std::fmt::Write;
        let _ = write!(&mut s, "{b:02x}");
    }
    s
}

fn random_i64() -> i64 {
    let mut buf = [0u8; 8];
    if getrandom::fill(&mut buf).is_ok() {
        i64::from_le_bytes(buf)
    } else {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos() as i64)
            .unwrap_or(123456789)
    }
}
