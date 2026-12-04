use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::RwLock;

pub const DEVICE_MODEL: &str = "Android";
pub const SYSTEM_VERSION: &str = "Android 14";
pub const APP_VERSION: &str = "1.0.0";
pub const LANG_CODE: &str = "en";

pub struct TokenBucket {
    capacity_mb: f64,
    min_rate_mbs: f64,
    max_rate_mbs: f64,
    state: Mutex<(f64, Instant, f64)>,
}

impl TokenBucket {
    pub fn new(
        initial_rate_mbs: f64,
        min_rate_mbs: f64,
        max_rate_mbs: f64,
        capacity_mb: f64,
    ) -> Self {
        Self {
            capacity_mb,
            min_rate_mbs,
            max_rate_mbs,
            state: Mutex::new((capacity_mb, Instant::now(), initial_rate_mbs)),
        }
    }

    pub async fn acquire(&self, size_bytes: usize, is_unlimited: bool) {
        if is_unlimited || size_bytes == 0 {
            return;
        }

        let needed_mb = ((size_bytes as f64) / (1024.0 * 1024.0)).min(self.capacity_mb);
        loop {
            let wait_duration = {
                let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
                let now = Instant::now();
                let elapsed = now.duration_since(state.1).as_secs_f64();
                state.1 = now;
                state.0 = (state.0 + elapsed * state.2).min(self.capacity_mb);

                if state.0 >= needed_mb {
                    state.0 -= needed_mb;
                    return;
                }

                let deficit = needed_mb - state.0;
                let wait_secs = deficit / state.2.max(0.1);
                Duration::from_secs_f64(wait_secs.clamp(0.001, 0.2))
            };

            tokio::time::sleep(wait_duration).await;
        }
    }

    pub fn apply_aimd_increase(&self) {
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        state.2 = (state.2 + 0.5).min(self.max_rate_mbs);
    }

    pub fn apply_aimd_decrease(&self) {
        let mut state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        state.2 = (state.2 * 0.7).max(self.min_rate_mbs);
    }

    pub fn get_current_rate_mbs(&self) -> f64 {
        let state = self.state.lock().unwrap_or_else(|e| e.into_inner());
        state.2
    }
}

pub struct AntiBanPacer {
    initial_rate_mbs: f64,
    max_rate_mbs: f64,
    capacity_mb: f64,
    token_bucket: TokenBucket,
    slot_buckets: RwLock<HashMap<usize, Arc<TokenBucket>>>,
    slot_success_bytes: RwLock<HashMap<usize, u64>>,
    slot_cooldowns: RwLock<HashMap<usize, Instant>>,
    success_bytes: AtomicU64,
    total_delivered_bytes: AtomicU64,
    window_start_ms: AtomicU64,
    window_bytes: AtomicU64,
    last_window_mbs_bits: AtomicU64,
    started_at: Instant,
}

impl AntiBanPacer {
    pub fn new(initial_rate_mbs: f64, max_rate_mbs: f64, capacity_mb: f64) -> Self {
        Self {
            initial_rate_mbs,
            max_rate_mbs,
            capacity_mb,
            token_bucket: TokenBucket::new(initial_rate_mbs, 2.0, max_rate_mbs, capacity_mb),
            slot_buckets: RwLock::new(HashMap::new()),
            slot_success_bytes: RwLock::new(HashMap::new()),
            slot_cooldowns: RwLock::new(HashMap::new()),
            success_bytes: AtomicU64::new(0),
            total_delivered_bytes: AtomicU64::new(0),
            window_start_ms: AtomicU64::new(0),
            window_bytes: AtomicU64::new(0),
            last_window_mbs_bits: AtomicU64::new(0.0f64.to_bits()),
            started_at: Instant::now(),
        }
    }

    async fn get_bucket(&self, slot: usize) -> Arc<TokenBucket> {
        {
            let map = self.slot_buckets.read().await;
            if let Some(bucket) = map.get(&slot) {
                return Arc::clone(bucket);
            }
        }
        let mut map = self.slot_buckets.write().await;
        Arc::clone(map.entry(slot).or_insert_with(|| {
            Arc::new(TokenBucket::new(
                self.initial_rate_mbs,
                2.0,
                self.max_rate_mbs,
                self.capacity_mb,
            ))
        }))
    }

    pub async fn wait_for_slot(&self, slot: usize, chunk_size: usize, is_express: bool) {
        let cooldown = {
            let map = self.slot_cooldowns.read().await;
            map.get(&slot).copied()
        };
        if let Some(until) = cooldown {
            let now = Instant::now();
            if now < until {
                tokio::time::sleep(until - now).await;
            }
        }
        let bucket = self.get_bucket(slot).await;
        bucket.acquire(chunk_size, is_express).await;
    }

    pub async fn report_success(&self, slot: usize, bytes: usize) {
        self.total_delivered_bytes
            .fetch_add(bytes as u64, Ordering::Relaxed);
        self.record_throughput_sample(bytes as u64);

        let bucket = self.get_bucket(slot).await;
        let should_increase = {
            let mut map = self.slot_success_bytes.write().await;
            let entry = map.entry(slot).or_insert(0);
            *entry = entry.saturating_add(bytes as u64);
            if *entry >= 4 * 1024 * 1024 {
                *entry = 0;
                true
            } else {
                false
            }
        };
        if should_increase {
            bucket.apply_aimd_increase();
        }
        let prev = self
            .success_bytes
            .fetch_add(bytes as u64, Ordering::Relaxed);
        if prev.saturating_add(bytes as u64) >= 4 * 1024 * 1024 {
            self.success_bytes.store(0, Ordering::Relaxed);
            self.token_bucket.apply_aimd_increase();
        }
    }

    pub fn record_delivered_bytes(&self, bytes: usize) {
        if bytes == 0 {
            return;
        }
        self.total_delivered_bytes
            .fetch_add(bytes as u64, Ordering::Relaxed);
        self.record_throughput_sample(bytes as u64);
    }

    fn record_throughput_sample(&self, bytes: u64) {
        let now_ms = self.started_at.elapsed().as_millis() as u64;
        let start_ms = self.window_start_ms.load(Ordering::Relaxed);
        let elapsed_ms = now_ms.saturating_sub(start_ms);
        let acc = self.window_bytes.fetch_add(bytes, Ordering::Relaxed) + bytes;
        if elapsed_ms >= 1000 {
            let mbs = (acc as f64 / (1024.0 * 1024.0)) / (elapsed_ms as f64 / 1000.0);
            self.last_window_mbs_bits
                .store(mbs.to_bits(), Ordering::Relaxed);
            self.window_bytes.store(0, Ordering::Relaxed);
            self.window_start_ms.store(now_ms, Ordering::Relaxed);
        }
    }

    pub async fn report_flood_wait(&self, slot: usize, seconds: u64) {
        let clamped_secs = seconds.min(86_400).saturating_add(1);
        let now = Instant::now();
        let until = now
            .checked_add(Duration::from_secs(clamped_secs))
            .unwrap_or(now);
        {
            let mut map = self.slot_cooldowns.write().await;
            map.retain(|_, v| *v > now);
            map.entry(slot)
                .and_modify(|existing| {
                    if until > *existing {
                        *existing = until;
                    }
                })
                .or_insert(until);
        }
        {
            let mut success_map = self.slot_success_bytes.write().await;
            success_map.insert(slot, 0);
        }
        let bucket = self.get_bucket(slot).await;
        bucket.apply_aimd_decrease();
        self.success_bytes.store(0, Ordering::Relaxed);
        self.token_bucket.apply_aimd_decrease();
    }

    pub async fn cooldown_remaining_secs(&self, slot: usize) -> Option<u64> {
        let map = self.slot_cooldowns.read().await;
        let until = *map.get(&slot)?;
        let now = Instant::now();
        if now < until {
            let rem_ms = until.saturating_duration_since(now).as_millis();
            Some(rem_ms.div_ceil(1000).max(1) as u64)
        } else {
            None
        }
    }

    pub async fn is_cooling(&self, slot: usize) -> bool {
        self.cooldown_remaining_secs(slot).await.is_some()
    }

    pub fn get_throughput_mbs(&self) -> f64 {
        let now_ms = self.started_at.elapsed().as_millis() as u64;
        let start_ms = self.window_start_ms.load(Ordering::Relaxed);
        let elapsed_ms = now_ms.saturating_sub(start_ms);
        if elapsed_ms > 5000 {
            return 0.0;
        }
        let live = f64::from_bits(self.last_window_mbs_bits.load(Ordering::Relaxed));
        if live > 0.0 {
            (live * 100.0).round() / 100.0
        } else {
            let acc = self.window_bytes.load(Ordering::Relaxed);
            if acc > 0 && elapsed_ms > 50 {
                let mbs = (acc as f64 / (1024.0 * 1024.0)) / (elapsed_ms as f64 / 1000.0);
                (mbs * 100.0).round() / 100.0
            } else {
                0.0
            }
        }
    }

    #[allow(dead_code)]
    pub fn pacer_rate_mbs(&self) -> f64 {
        self.token_bucket.get_current_rate_mbs()
    }
}

pub fn extract_flood_wait_secs(err_str: &str) -> Option<u64> {
    let pos = err_str
        .find("FLOOD_WAIT")
        .or_else(|| err_str.find("FLOOD_PREMIUM_WAIT"))?;
    let sub = &err_str[pos..];
    if let Some(v_pos) = sub.find("Some(") {
        let num_str: String = sub[v_pos + 5..]
            .chars()
            .take_while(|c| c.is_ascii_digit())
            .collect();
        if let Ok(secs) = num_str.parse::<u64>() {
            return Some(secs);
        }
    }
    let digits: String = sub
        .chars()
        .skip_while(|c| !c.is_ascii_digit())
        .take_while(|c| c.is_ascii_digit())
        .collect();
    digits.parse::<u64>().ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_pacer_flood_wait_and_aimd() {
        let pacer = AntiBanPacer::new(10.0, 20.0, 16.0);
        assert!(!pacer.is_cooling(0).await);
        let r0 = pacer.pacer_rate_mbs();
        pacer.report_success(0, 5 * 1024 * 1024).await;
        assert!(pacer.pacer_rate_mbs() > r0);

        pacer.report_flood_wait(1, 2).await;
        assert!(pacer.is_cooling(1).await);
        assert!(!pacer.is_cooling(0).await);
    }

    #[test]
    fn test_extract_flood_wait() {
        assert_eq!(
            extract_flood_wait_secs("RpcError { name: \"FLOOD_WAIT\", value: Some(42) }"),
            Some(42)
        );
        assert_eq!(extract_flood_wait_secs("FLOOD_PREMIUM_WAIT_19"), Some(19));
        assert_eq!(extract_flood_wait_secs("CHANNEL_PRIVATE"), None);
    }
}
