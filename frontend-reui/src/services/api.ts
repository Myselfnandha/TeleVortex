import type { ContextualErrorInfo } from '@/components/ErrorStateBanner';
import type {
  AuthStatus,
  DeviceAuthStatus,
  SecondaryAuthStatus,
  QrStartResponse,
  QrStatusResponse,
  ChatItem,
  ChatMessagesResponse,
  ChatReconcileResponse,
  HydrateMessagesResponse,
  CinemaVideo,
  ContinueWatchingItem,
  SnifferFeedItem,
  SystemNetworkInfo,
  TelemetryStats,
  UploadHistoryItem,
} from '@/types';

export class ApiRequestError extends Error {
  status: number;
  method: string;
  endpoint: string;
  detail: string;
  retryAfter?: number;
  timestamp: string;

  constructor(
    message: string,
    opts: { status: number; method: string; endpoint: string; detail?: string; retryAfter?: number }
  ) {
    super(message);
    this.name = 'ApiRequestError';
    this.status = opts.status;
    this.method = opts.method;
    this.endpoint = opts.endpoint;
    this.detail = opts.detail || message;
    this.retryAfter = opts.retryAfter;
    this.timestamp = new Date().toISOString();
  }
}

export function toContextualError(
  err: unknown,
  context: string,
  fallbackMessage = 'Unexpected error while contacting backend.'
): ContextualErrorInfo {
  if (err instanceof ApiRequestError) {
    return {
      title: err.status === 0 ? 'Network Unreachable' : `Request Failed (${err.status})`,
      message: err.detail || err.message || fallbackMessage,
      context,
      status: err.status || undefined,
      endpoint: `${err.method} ${err.endpoint}`,
      timestamp: err.timestamp,
    };
  }
  const anyErr = err as { message?: string; status?: number } | undefined;
  return {
    title: anyErr?.status ? `Request Failed (${anyErr.status})` : 'Operation Failed',
    message: anyErr?.message || fallbackMessage,
    context,
    status: anyErr?.status,
    timestamp: new Date().toISOString(),
  };
}

class ApiService {
  private authErrorListeners = new Set<() => void>();
  private tokenChangeListeners = new Set<(token: string) => void>();
  private accountResetListeners = new Set<(reason: string) => void>();

  constructor() {
    this.scrubLegacyInsecureTokens();
  }

  public onAuthRequired(fn: () => void) {
    this.authErrorListeners.add(fn);
    return () => this.authErrorListeners.delete(fn);
  }

  public onTokenChange(fn: (token: string) => void) {
    this.tokenChangeListeners.add(fn);
    return () => this.tokenChangeListeners.delete(fn);
  }

  public onAccountReset(fn: (reason: string) => void) {
    this.accountResetListeners.add(fn);
    return () => this.accountResetListeners.delete(fn);
  }

  private notifyAccountReset(reason: string) {
    this.accountResetListeners.forEach((fn) => fn(reason));
  }

  private scrubLegacyInsecureTokens() {
    try {
      const legacyLocal = localStorage.getItem('tg_api_auth_token');
      if (legacyLocal) {
        if (!sessionStorage.getItem('tg_api_auth_token')) {
          sessionStorage.setItem('tg_api_auth_token', legacyLocal.trim());
        }
        localStorage.removeItem('tg_api_auth_token');
      }
      if (typeof document !== 'undefined' && /(?:^|;\s*)tg_device_token=/.test(document.cookie)) {
        document.cookie = 'tg_device_token=; path=/; max-age=0; SameSite=Lax';
      }
    } catch (err) {
      console.debug('Legacy token scrub unavailable:', err);
    }
  }

  public getStoredToken(): string {
    try {
      const session = sessionStorage.getItem('tg_api_auth_token');
      if (session) return session.trim();
    } catch (err) {
      console.debug('SessionStorage read unavailable:', err);
    }
    return '';
  }

  public setStoredToken(token: string) {
    const clean = token.trim();
    const prev = this.getStoredToken();
    try {
      localStorage.removeItem('tg_api_auth_token');
      if (typeof document !== 'undefined') {
        document.cookie = 'tg_device_token=; path=/; max-age=0; SameSite=Lax';
      }
      if (clean) {
        sessionStorage.setItem('tg_api_auth_token', clean);
      } else {
        sessionStorage.removeItem('tg_api_auth_token');
      }
    } catch (err) {
      console.debug('SessionStorage write unavailable:', err);
    }
    if (clean !== prev) {
      this.tokenChangeListeners.forEach((fn) => fn(clean));
    }
  }

  private async request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
    const token = this.getStoredToken();
    const authHeaders: Record<string, string> = {};
    if (token) {
      authHeaders['Authorization'] = `Bearer ${token}`;
      authHeaders['X-API-Key'] = token;
    }

    const method = (options.method || 'GET').toUpperCase();
    let res: Response;
    try {
      res = await fetch(endpoint, {
        ...options,
        credentials: 'include',
        headers: {
          'Accept': 'application/json',
          ...authHeaders,
          ...(options.headers || {}),
        },
      });
    } catch (networkErr: any) {
      if (networkErr?.name === 'AbortError') {
        throw networkErr;
      }
      throw new ApiRequestError(
        networkErr?.message || `Network failure connecting to ${endpoint}`,
        { status: 0, method, endpoint, detail: networkErr?.message || 'Unable to reach backend server.' }
      );
    }

    if (res.status === 401 && !endpoint.includes('/api/auth/device/') && !endpoint.startsWith('/api/v3/')) {
      this.authErrorListeners.forEach((fn) => fn());
    }

    if (!res.ok) {
      let errorMsg = `HTTP Error ${res.status}`;
      const rawRetry = res.headers?.get?.('Retry-After');
      let retryAfter = rawRetry ? Number(rawRetry) : undefined;
      if (retryAfter !== undefined && (!Number.isFinite(retryAfter) || retryAfter <= 0)) {
        retryAfter = undefined;
      }
      try {
        const errorData = await res.json();
        if (typeof errorData.retry_after === 'number' && errorData.retry_after > 0) {
          retryAfter = errorData.retry_after;
        }
        if (Array.isArray(errorData.detail)) {
          errorMsg = errorData.detail
            .map((d: any) => {
              const field = d.loc ? d.loc[d.loc.length - 1] : '';
              return field ? `${field}: ${d.msg}` : d.msg;
            })
            .join('; ');
        } else if (typeof errorData.detail === 'string') {
          errorMsg = errorData.detail;
        } else if (errorData.message) {
          errorMsg = errorData.message;
        }
      } catch {
        // Fallback to HTTP status
      }
      throw new ApiRequestError(errorMsg, {
        status: res.status,
        method,
        endpoint,
        detail: errorMsg,
        retryAfter,
      });
    }

    return res.json() as Promise<T>;
  }

  // Device Auth endpoints
  async getDeviceAuthStatus(): Promise<DeviceAuthStatus> {
    return this.request<DeviceAuthStatus>('/api/auth/device/status');
  }

  async deviceLogin(token: string): Promise<{ success: boolean; message: string; token?: string }> {
    const res = await this.request<{ success: boolean; message: string; token?: string }>('/api/auth/device/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    });
    if (res.success && token) {
      this.setStoredToken(token);
    }
    return res;
  }

  async deviceLogout(): Promise<{ success: boolean; message: string }> {
    this.setStoredToken('');
    return this.request('/api/auth/device/logout', { method: 'POST' });
  }

  async createLanPairCode(): Promise<{ code: string; expires_in: number }> {
    return this.request('/api/auth/lan/pair-code', { method: 'POST' });
  }

  async pairLanDevice(code: string): Promise<{ success: boolean; message: string }> {
    return this.request('/api/auth/lan/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: code.trim() }),
    });
  }

  async listLanDevices(): Promise<{
    devices: Array<{ device_id: string; label: string; ip: string; created_at: number; expires_at: number; revoked: boolean }>;
  }> {
    return this.request('/api/auth/lan/devices');
  }

  async revokeLanDevice(deviceId: string): Promise<{ success: boolean; device_id: string }> {
    return this.request(`/api/auth/lan/devices/${encodeURIComponent(deviceId)}/revoke`, {
      method: 'POST',
    });
  }

  // Auth endpoints
  async getAuthStatus(): Promise<AuthStatus> {
    return this.request<AuthStatus>('/api/auth/status');
  }

  async sendCode(phone: string): Promise<{ phone_code_hash: string; message?: string }> {
    return this.request('/api/auth/send-code', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone }),
    });
  }

  async signIn(phone: string, code: string, phone_code_hash: string): Promise<AuthStatus> {
    return this.request('/api/auth/sign-in', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone, code, phone_code_hash }),
    });
  }

  async verify2FA(password: string): Promise<AuthStatus> {
    return this.request('/api/auth/2fa', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  }

  async startQrLogin(): Promise<QrStartResponse> {
    return this.request<QrStartResponse>('/api/auth/qr/start', { method: 'POST' });
  }

  async getQrStatus(): Promise<QrStatusResponse> {
    return this.request<QrStatusResponse>('/api/auth/qr/status');
  }

  async cancelQrLogin(): Promise<{ status: string }> {
    return this.request('/api/auth/qr/cancel', { method: 'POST' });
  }

  async logout(): Promise<{ success: boolean }> {
    this.notifyAccountReset('logout');
    return this.request('/api/auth/logout', { method: 'POST' });
  }

  // Secondary Account (Multi-Account Turbo 2x Speed) endpoints
  async startSecondaryQrLogin(): Promise<QrStartResponse> {
    return this.request<QrStartResponse>('/api/auth/secondary/qr/start', { method: 'POST' });
  }

  async getSecondaryQrStatus(): Promise<QrStatusResponse> {
    return this.request<QrStatusResponse>('/api/auth/secondary/qr/status');
  }

  async getSecondaryAuthStatus(): Promise<SecondaryAuthStatus> {
    return this.request<SecondaryAuthStatus>('/api/auth/secondary/status');
  }

  async sendSecondaryCode(phone: string): Promise<{ phone_code_hash: string; message?: string }> {
    return this.request('/api/auth/secondary/send-code', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone }),
    });
  }

  async signInSecondary(phone: string, code: string, phone_code_hash: string): Promise<any> {
    return this.request('/api/auth/secondary/sign-in', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone, code, phone_code_hash }),
    });
  }

  async verifySecondary2FA(password: string): Promise<any> {
    return this.request('/api/auth/secondary/2fa', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  }

  async importSecondarySessionString(sessionString: string): Promise<any> {
    return this.request('/api/auth/secondary/session-string', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_string: sessionString }),
    });
  }

  async logoutSecondary(): Promise<{ status: string }> {
    return this.request('/api/auth/secondary/logout', { method: 'POST' });
  }

  async toggleSecondaryTurbo(enabled: boolean): Promise<{ enabled: boolean }> {
    return this.request('/api/auth/secondary/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
  }

  // Multi-Account Turbo Add-Another-Account workflow endpoints
  async getTurboAccounts(): Promise<{ accounts: import('@/types').TurboLinkedAccount[]; turbo_accounts: import('@/types').TurboLinkedAccount[]; max_accounts: number }> {
    return this.request('/api/auth/turbo/accounts');
  }

  async startAddTurboQrLogin(): Promise<QrStartResponse & { slot?: number }> {
    return this.request('/api/auth/turbo/accounts/add/qr/start', { method: 'POST' });
  }

  async getAddTurboQrStatus(): Promise<QrStatusResponse & { slot?: number; duplicate_account?: boolean }> {
    return this.request('/api/auth/turbo/accounts/add/qr/status');
  }

  async cancelAddTurboAuth(): Promise<{ status: string }> {
    return this.request('/api/auth/turbo/accounts/add/cancel', { method: 'POST' });
  }

  async sendAddTurboCode(phone: string): Promise<{ slot?: number; phone_code_hash: string; message?: string }> {
    return this.request('/api/auth/turbo/accounts/add/send-code', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone }),
    });
  }

  async signInAddTurbo(phone: string, code: string, phone_code_hash: string): Promise<any> {
    return this.request('/api/auth/turbo/accounts/add/sign-in', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone, code, phone_code_hash }),
    });
  }

  async verifyAddTurbo2FA(password: string): Promise<any> {
    return this.request('/api/auth/turbo/accounts/add/2fa', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  }

  async importAddTurboSessionString(sessionString: string): Promise<any> {
    return this.request('/api/auth/turbo/accounts/add/session-string', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_string: sessionString }),
    });
  }

  async logoutTurboSlot(slot: number): Promise<{ status: string; slot: number }> {
    return this.request(`/api/auth/turbo/accounts/${slot}/logout`, { method: 'POST' });
  }

  // Chats endpoints
  async getChats(forceRefresh = false): Promise<ChatItem[]> {
    return this.request<ChatItem[]>(`/api/chats${forceRefresh ? '?force_refresh=true' : ''}`);
  }

  async getChatMessages(
    chatId: string | number,
    limit = 35,
    offsetId = 0,
    search?: string,
    mediaFilter?: string,
    syncOptions?: {
      minId?: number;
      maxId?: number;
      direction?: 'backward' | 'forward';
      fetchAll?: boolean;
      reconcileRecent?: number;
    }
  ): Promise<ChatMessagesResponse> {
    const params = new URLSearchParams({
      limit: String(limit),
      offset_id: String(offsetId),
    });
    if (search && search.trim()) params.set('search', search.trim());
    if (mediaFilter && mediaFilter.trim()) params.set('media_filter', mediaFilter.trim());
    if (syncOptions?.minId && syncOptions.minId > 0) params.set('min_id', String(syncOptions.minId));
    if (syncOptions?.maxId && syncOptions.maxId > 0) params.set('max_id', String(syncOptions.maxId));
    if (syncOptions?.direction) params.set('direction', syncOptions.direction);
    if (syncOptions?.fetchAll) params.set('fetch_all', 'true');
    if (syncOptions?.reconcileRecent && syncOptions.reconcileRecent > 0) {
      params.set('reconcile_recent', String(syncOptions.reconcileRecent));
    }
    return this.request<ChatMessagesResponse>(
      `/api/chats/${encodeURIComponent(chatId)}/messages?${params.toString()}`
    );
  }

  async reconcileChat(
    chatId: string | number,
    payload: {
      min_id?: number;
      max_id?: number;
      known_ids?: number[];
      window_size?: number;
      limit?: number;
      fetch_all?: boolean;
    }
  ): Promise<ChatReconcileResponse> {
    return this.request<ChatReconcileResponse>(
      `/api/chats/${encodeURIComponent(chatId)}/reconcile`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    );
  }

  async hydrateChatMessages(
    chatId: string | number,
    messageIds: number[],
    options?: { accountId?: string; signal?: AbortSignal }
  ): Promise<HydrateMessagesResponse> {
    const acctQuery =
      options?.accountId && options.accountId !== 'default'
        ? `?account_id=${encodeURIComponent(options.accountId)}`
        : '';
    return this.request<HydrateMessagesResponse>(
      `/api/chats/${encodeURIComponent(chatId)}/messages/hydrate${acctQuery}`,
      {
        method: 'POST',
        signal: options?.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_ids: messageIds }),
      }
    );
  }

  async getSyncReplay(sinceSeq: number, accountId = 'default'): Promise<{
    version: number;
    reconcile_required: boolean;
    reason?: string;
    latest_seq: number;
    has_more?: boolean;
    events: any[];
  }> {
    return this.request(
      `/api/sync/replay?since_seq=${encodeURIComponent(String(sinceSeq))}&account_id=${encodeURIComponent(accountId)}`
    );
  }

  async sendChatMessage(
    chatId: string | number,
    text: string,
    options?: { replyToMsgId?: number; silent?: boolean; clientNonce?: string }
  ): Promise<{
    success: boolean;
    message_id?: number;
    canonical_peer_id?: string;
    account_id?: string;
    client_nonce?: string;
    message?: import('@/types').ChatMessage | null;
  }> {
    const body: Record<string, any> = { text };
    if (options?.replyToMsgId) body.reply_to_msg_id = options.replyToMsgId;
    if (options?.silent) body.silent = true;
    if (options?.clientNonce) body.client_nonce = options.clientNonce;
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/send`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  sendChatFileWithProgress(
    chatId: string | number,
    file: File,
    options: {
      caption?: string;
      replyToMsgId?: number;
      asDocument?: boolean;
      asVoice?: boolean;
      silent?: boolean;
      onProgress?: (pct: number) => void;
    } = {}
  ): Promise<{ success: boolean; message_id?: number; message?: import('@/types').ChatMessage }> {
    return new Promise((resolve, reject) => {
      const formData = new FormData();
      formData.append('file', file);
      if (options.caption) formData.append('caption', options.caption);
      if (options.replyToMsgId) formData.append('reply_to_msg_id', String(options.replyToMsgId));
      formData.append('as_document', String(Boolean(options.asDocument)));
      formData.append('as_voice', String(Boolean(options.asVoice)));
      formData.append('silent', String(Boolean(options.silent)));

      const xhr = new XMLHttpRequest();
      xhr.open('POST', `/api/chats/${encodeURIComponent(chatId)}/send_file`, true);
      xhr.withCredentials = true;
      const token = this.getStoredToken();
      if (token) {
        xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      }
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && options.onProgress) {
          options.onProgress(Math.min(99, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText || '{}');
          if (xhr.status >= 200 && xhr.status < 300) {
            options.onProgress?.(100);
            resolve(data);
          } else {
            reject(new Error(data?.detail || `Upload failed (${xhr.status})`));
          }
        } catch {
          reject(new Error(`Upload failed (${xhr.status})`));
        }
      };
      xhr.onerror = () => reject(new Error('Network error while uploading file to chat.'));
      xhr.send(formData);
    });
  }

  async editChatMessage(chatId: string | number, messageId: number, text: string): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
  }

  async deleteChatMessage(chatId: string | number, messageId: number, revoke = true): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}?revoke=${revoke}`, {
      method: 'DELETE',
    });
  }

  async forwardChatMessage(
    chatId: string | number,
    messageId: number,
    targetChatId: string | number,
    dropAuthor = false
  ): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/forward`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_chat_id: targetChatId, drop_author: dropAuthor }),
    });
  }

  async reactChatMessage(chatId: string | number, messageId: number, emoji: string | null): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/react`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ emoji }),
    });
  }

  async pinChatMessage(chatId: string | number, messageId: number, unpin = false): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/pin`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ unpin, notify: false }),
    });
  }

  async clickChatButton(
    chatId: string | number,
    messageId: number,
    row: number,
    col: number
  ): Promise<{ success: boolean; message?: string | null; updated_message?: import('@/types').ChatMessage | null }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/button`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ row, col }),
    });
  }

  async voteChatPoll(chatId: string | number, messageId: number, options: string[]): Promise<{ success: boolean; message?: import('@/types').ChatMessage }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/vote`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ options }),
    });
  }

  async markChatRead(chatId: string | number, maxId = 0): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/read`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ max_id: maxId }),
    });
  }

  async getChatInfo(chatId: string | number): Promise<import('@/types').ChatInfo> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/info`);
  }

  async getChatMessageContext(
    chatId: string | number,
    messageId: number,
    limit = 35
  ): Promise<{
    success: boolean;
    chat_id: string;
    canonical_peer_id: string;
    account_id: string;
    target_message_id: number;
    messages: import('@/types').ChatMessage[];
  }> {
    return this.request(
      `/api/chats/${encodeURIComponent(chatId)}/messages/${messageId}/context?limit=${encodeURIComponent(String(limit))}`
    );
  }

  async sendChatTyping(chatId: string | number): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/typing`, { method: 'POST' });
  }

  async resolveChat(query: string, join = false): Promise<{ success: boolean; chat: ChatItem; message_id?: number | null }> {
    return this.request('/api/chats/resolve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, join }),
    });
  }

  async joinChat(chatId: string | number): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/join`, { method: 'POST' });
  }

  async leaveChat(chatId: string | number): Promise<{ success: boolean }> {
    return this.request(`/api/chats/${encodeURIComponent(chatId)}/leave`, { method: 'POST' });
  }

  // Upload endpoints
  async uploadFileDirect(formData: FormData): Promise<any> {
    return this.request('/api/upload', {
      method: 'POST',
      body: formData,
    });
  }

  async completeChunkUpload(payload: {
    upload_id: string;
    filename: string;
    total_size: number;
    chat_id: string | number;
    caption?: string;
    send_as?: string;
    silent?: boolean;
    auto_split?: boolean;
  }): Promise<any> {
    return this.request('/api/upload/chunk/complete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async getChunkUploadStatus(
    uploadId: string,
    filename: string,
    chunkSize: number = 10 * 1024 * 1024
  ): Promise<{
    exists: boolean;
    received_bytes: number;
    next_chunk_index: number;
    total_chunks_received: number;
  }> {
    return this.request(
      `/api/upload/chunk/status?upload_id=${encodeURIComponent(uploadId)}&filename=${encodeURIComponent(filename)}&chunk_size=${chunkSize}`
    );
  }

  async updatePlaybackProgress(
    payload: {
      chat_id: string | number;
      message_id: number;
      filename: string;
      position_seconds: number;
      duration_seconds: number;
      file_size?: number;
      thumbnail_url?: string;
      last_chunk_index?: number;
      last_byte_offset?: number;
    },
    keepalive: boolean = false
  ): Promise<any> {
    return this.request('/api/media/playback_progress', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive,
    });
  }

  async pauseTask(taskId: string): Promise<any> {
    return this.request(`/api/tasks/${encodeURIComponent(taskId)}/pause`, { method: 'POST' });
  }

  async resumeTask(taskId: string): Promise<any> {
    return this.request(`/api/tasks/${encodeURIComponent(taskId)}/resume`, { method: 'POST' });
  }

  async cancelTask(taskId: string): Promise<any> {
    return this.request(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' });
  }

  async pauseAllUploads(): Promise<any> {
    return this.request('/api/upload/batch/pause', { method: 'POST' });
  }

  async resumeAllUploads(): Promise<any> {
    return this.request('/api/upload/batch/resume', { method: 'POST' });
  }

  async cancelAllUploads(): Promise<any> {
    return this.request('/api/upload/batch/cancel', { method: 'POST' });
  }

  async clearCompletedUploads(): Promise<any> {
    return this.request('/api/upload/batch/clear', { method: 'POST' });
  }

  async setSpeedLimit(limitMbS: number): Promise<any> {
    return this.request('/api/settings/speed_limit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ limit_mb_s: limitMbS }),
    });
  }

  // History endpoints
  async getHistory(): Promise<UploadHistoryItem[]> {
    return this.request<UploadHistoryItem[]>('/api/history');
  }

  async clearHistory(): Promise<{ deleted: number }> {
    return this.request<{ deleted: number }>('/api/history/clear', { method: 'DELETE' });
  }

  // Sniffer endpoints
  async getSnifferStatus(): Promise<{
    active: boolean;
    active_channels: string[];
    detected_managers: Record<string, string>;
  }> {
    return this.request('/api/sniffer/status');
  }

  async getSnifferFeed(): Promise<SnifferFeedItem[]> {
    return this.request<SnifferFeedItem[]>('/api/sniffer/feed');
  }

  async clearSnifferFeed(): Promise<{ success: boolean }> {
    return this.request<{ success: boolean }>('/api/sniffer/feed/clear', { method: 'POST' });
  }

  async addWatchedChannel(channel: string): Promise<{ success: boolean }> {
    return this.request('/api/sniffer/channels/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ channel }),
    });
  }

  async removeWatchedChannel(channel: string): Promise<{ success: boolean }> {
    return this.request('/api/sniffer/channels/remove', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ channel }),
    });
  }

  async triggerFdmDownload(downloadUrl: string): Promise<any> {
    return this.request('/api/proxy/trigger', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: downloadUrl, manager: 'fdm' }),
    });
  }

  async triggerFdm(chatId: string | number, messageId: number, filename?: string): Promise<{ success: boolean; manager?: string; url?: string }> {
    const encName = filename ? `/${encodeURIComponent(filename)}` : '';
    const dlUrl = `/dl/${encodeURIComponent(String(chatId))}/${messageId}${encName}`;
    return this.request('/api/proxy/trigger', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        chat_id: chatId,
        message_id: messageId,
        url: dlUrl,
        manager: 'fdm',
      }),
    });
  }

  // Cinema endpoints
  async getCinemaVideos(chatId: string | number, forceRefresh = false): Promise<{ videos: CinemaVideo[] }> {
    const url = `/api/media/videos/${encodeURIComponent(String(chatId))}${forceRefresh ? '?force_refresh=true&limit=250' : '?limit=250'}`;
    const res = await this.request<{ videos: any[] }>(url);
    const normalized = (res.videos || []).map((v) => {
      const sizeVal = Number(v.size ?? v.file_size ?? 0);
      const widthVal = Number(v.width ?? 0);
      const heightVal = Number(v.height ?? 0);
      let resStr = v.resolution;
      if (!resStr && heightVal > 0) {
        if (heightVal >= 2160 || widthVal >= 3840) resStr = '4K';
        else if (heightVal >= 1080 || widthVal >= 1920) resStr = '1080p';
        else if (heightVal >= 720 || widthVal >= 1280) resStr = '720p';
        else if (heightVal >= 480) resStr = '480p';
        else resStr = `${heightVal}p`;
      }
      return {
        ...v,
        size: sizeVal,
        file_size: sizeVal,
        resolution: resStr,
      } as CinemaVideo;
    });
    return { ...res, videos: normalized };
  }

  async getMobilePlaybackInfo(chatId: string | number, messageId: number, filename?: string): Promise<{
    host?: string;
    lan_ip?: string;
    lan_stream_url?: string;
    lan_qrcode_data_url?: string;
    lan_subtitles_url?: string;
    stream_url?: string;
    filename?: string;
    playback_token_expires_in_seconds?: number;
  }> {
    const q = filename ? `?filename=${encodeURIComponent(filename)}` : '';
    return this.request(`/api/media/mobile_info/${encodeURIComponent(String(chatId))}/${messageId}${q}`);
  }

  async launchVlc(chatId: string | number, messageId: number, filename?: string): Promise<{ success: boolean; pid?: number; message?: string }> {
    const q = filename ? `?filename=${encodeURIComponent(filename)}` : '';
    return this.request(`/api/media/vlc/launch/${encodeURIComponent(String(chatId))}/${messageId}${q}`, { method: 'POST' });
  }

  async launchVlcBatch(items: CinemaVideo[], title?: string): Promise<{ success: boolean; pid?: number; message?: string }> {
    return this.request('/api/media/vlc/launch_batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items, title: title || 'Season Binge' }),
    });
  }

  async prewarmMedia(chatId: string | number, messageId: number): Promise<{ status: string }> {
    return this.request(`/api/media/prewarm/${encodeURIComponent(String(chatId))}/${messageId}`);
  }

  async probeMediaStreams(chatId: string | number, messageId: number): Promise<{
    chat_id: string;
    message_id: number;
    audio_tracks: { index: number; stream_index?: number; language?: string; title: string; codec?: string; channels?: number }[];
    subtitle_tracks: { index: number; stream_index?: number; language?: string; title: string; codec?: string; vtt_url: string }[];
  }> {
    return this.request(`/api/media/streams/${encodeURIComponent(String(chatId))}/${messageId}`);
  }

  async getContinueWatching(): Promise<ContinueWatchingItem[]> {
    return this.request<ContinueWatchingItem[]>('/api/media/continue_watching');
  }

  async removeContinueWatching(chatId: string | number, messageId: number): Promise<any> {
    return this.request(`/api/media/continue_watching/${encodeURIComponent(String(chatId))}/${messageId}`, {
      method: 'DELETE',
    });
  }

  async clearMediaCache(): Promise<{ success?: boolean; cleared?: boolean }> {
    return this.request('/api/media/cache/clear', { method: 'POST' });
  }

  async getMediaCacheStatus(): Promise<{ file_count?: number; total_bytes?: number; total_mb?: number; max_mb?: number; size_mb?: number }> {
    return this.request('/api/media/cache/status');
  }

  async getOfflineSaverStatus(): Promise<{ enabled: boolean }> {
    return this.request('/api/settings/offline_saver');
  }

  async toggleOfflineSaver(enabled: boolean): Promise<{ enabled: boolean }> {
    return this.request('/api/settings/offline_saver', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
  }

  // System & Telemetry endpoints
  async getSystemStats(): Promise<TelemetryStats> {
    return this.request<TelemetryStats>('/api/system/stats');
  }

  async getSystemNetwork(): Promise<SystemNetworkInfo> {
    return this.request<SystemNetworkInfo>('/api/system/network');
  }

  // ==================== TG Power Suite v3.0 Multi-Tenant API ====================

  async v3Register(payload: {
    username: string;
    password?: string;
    device_name?: string;
    device_fingerprint?: string;
    bootstrap_token?: string;
  }): Promise<import('@/types').V3RegisterResponse> {
    const res = await this.request<import('@/types').V3RegisterResponse>('/api/v3/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (res?.session_token) {
      this.setStoredToken(res.session_token);
    }
    return res;
  }

  async v3Login(payload: {
    username: string;
    password: string;
    device_name?: string;
    device_fingerprint?: string;
  }): Promise<import('@/types').V3LoginResponse> {
    const res = await this.request<import('@/types').V3LoginResponse>('/api/v3/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (res?.session_token) {
      this.setStoredToken(res.session_token);
    }
    return res;
  }

  async v3Logout(): Promise<void> {
    this.notifyAccountReset('v3_logout');
    try {
      await this.request('/api/v3/auth/logout', { method: 'POST' });
    } finally {
      this.setStoredToken('');
    }
  }

  async v3GetMe(): Promise<import('@/types').V3UserProfile> {
    return this.request<import('@/types').V3UserProfile>('/api/v3/auth/me');
  }

  async v3GetDevices(): Promise<import('@/types').V3DeviceInfo[]> {
    return this.request<import('@/types').V3DeviceInfo[]>('/api/v3/devices');
  }

  async v3ApproveDevice(deviceId: string, challengeCode?: string): Promise<{ message: string }> {
    return this.request(`/api/v3/devices/${encodeURIComponent(deviceId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ challenge_code: challengeCode }),
    });
  }

  async v3RevokeDevice(deviceId: string): Promise<{ message: string }> {
    return this.request(`/api/v3/devices/${encodeURIComponent(deviceId)}/revoke`, {
      method: 'POST',
    });
  }

  async v3StartLinkAttempt(role: 'primary' | 'turbo' = 'primary'): Promise<import('@/types').V3LinkAttempt> {
    return this.request<import('@/types').V3LinkAttempt>('/api/v3/telegram/link-attempts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role }),
    });
  }

  async v3GetLinkAttempt(attemptId: string): Promise<import('@/types').V3LinkAttempt> {
    return this.request<import('@/types').V3LinkAttempt>(`/api/v3/telegram/link-attempts/${encodeURIComponent(attemptId)}`);
  }

  async v3Submit2FA(attemptId: string, password: string): Promise<{ message: string }> {
    return this.request(`/api/v3/telegram/link-attempts/${encodeURIComponent(attemptId)}/2fa`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  }

  async v3CancelLinkAttempt(attemptId: string): Promise<{ message: string }> {
    return this.request(`/api/v3/telegram/link-attempts/${encodeURIComponent(attemptId)}/cancel`, {
      method: 'POST',
    });
  }

  async v3GetAccounts(): Promise<import('@/types').V3TelegramAccount[]> {
    return this.request<import('@/types').V3TelegramAccount[]>('/api/v3/telegram/accounts');
  }

  async v3UnlinkAccount(accountId: string): Promise<{ message: string }> {
    return this.request(`/api/v3/telegram/accounts/${encodeURIComponent(accountId)}`, {
      method: 'DELETE',
    });
  }

  async v3SetPrimaryAccount(accountId: string): Promise<{ message: string }> {
    return this.request(`/api/v3/telegram/accounts/${encodeURIComponent(accountId)}/set-primary`, {
      method: 'POST',
    });
  }

  async v3GetPendingDevices(): Promise<import('@/types').V3PendingDevice[]> {
    return this.request<import('@/types').V3PendingDevice[]>('/api/v3/devices/pending');
  }

  async v3GetTurboStatus(): Promise<import('@/types').V3TurboStatus> {
    return this.request<import('@/types').V3TurboStatus>('/api/v3/turbo/status');
  }

  async v3SetTurboMode(mode: string): Promise<{ status: string; mode: string }> {
    return this.request<{ status: string; mode: string }>('/api/v3/turbo/mode', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
    });
  }

  async v3IssueGrant(chatId: string | number, messageId: number, operation: string = 'stream'): Promise<import('@/types').V3PlaybackGrant> {
    return this.request<import('@/types').V3PlaybackGrant>('/api/v3/media/grants', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chat_id: String(chatId), message_id: messageId, operation }),
    });
  }

  async buildMediaAccessUrl(
    routePrefix: 'dl' | 'stream',
    chatId: string | number,
    messageId: number,
    filename: string,
    hasV3User: boolean,
    operation: 'stream' | 'download' = 'stream'
  ): Promise<string> {
    const cleanFilename = filename || `media_${messageId}.mp4`;
    const basePath = `/${routePrefix}/${encodeURIComponent(String(chatId))}/${messageId}/${encodeURIComponent(cleanFilename)}`;
    const origin = typeof window !== 'undefined' ? window.location.origin : '';
    if (hasV3User) {
      const grant = await this.v3IssueGrant(chatId, messageId, operation);
      return `${origin}${basePath}?grant=${encodeURIComponent(grant.token)}`;
    }
    try {
      const info = await this.getMobilePlaybackInfo(chatId, messageId, cleanFilename);
      const chosen = info.stream_url || info.lan_stream_url;
      if (chosen) {
        if (routePrefix === 'stream') {
          return chosen.replace('/dl/', '/stream/');
        }
        return chosen;
      }
    } catch {
      // Fallback to base relative/origin path when grant/info endpoint unavailable
    }
    return `${origin}${basePath}`;
  }

  async v3RevokeGrant(grantId: string): Promise<{ status: string; grant_id: string }> {
    return this.request(`/api/v3/media/grants/${encodeURIComponent(grantId)}`, {
      method: 'DELETE',
    });
  }

  // ==================== Upcoming Series Watcher & Quality Picker ====================

  async getSeriesTrackerState(limit = 80): Promise<import('@/types').SeriesTrackerState> {
    return this.request<import('@/types').SeriesTrackerState>(`/api/series-tracker/state?limit=${limit}`);
  }

  async upsertSeriesRule(payload: {
    title: string;
    aliases?: string[];
    last_season?: number;
    last_episode?: number;
    min_quality?: number;
    preferred_quality?: number;
    quality_wait_secs?: number;
    source_channels?: string[];
    auto_notify?: boolean;
    auto_download?: boolean;
    auto_save_me?: boolean;
    enabled?: boolean;
    scan_now?: boolean;
  }): Promise<{ success: boolean; rule: import('@/types').TrackedSeriesRule; scan?: any }> {
    return this.request('/api/series-tracker/rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async updateSeriesRule(
    ruleId: string,
    patch: Partial<{
      title: string;
      aliases: string[];
      last_season: number;
      last_episode: number;
      min_quality: number;
      preferred_quality: number;
      quality_wait_secs: number;
      source_channels: string[];
      auto_notify: boolean;
      auto_download: boolean;
      auto_save_me: boolean;
      enabled: boolean;
      scan_now: boolean;
    }>
  ): Promise<{ success: boolean; rule: import('@/types').TrackedSeriesRule; scan?: any }> {
    return this.request(`/api/series-tracker/rules/${encodeURIComponent(ruleId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
  }

  async markSeriesRuleWatched(
    ruleId: string
  ): Promise<{ success: boolean; marked_count: number; rule: import('@/types').TrackedSeriesRule }> {
    return this.request(`/api/series-tracker/rules/${encodeURIComponent(ruleId)}/mark-watched`, {
      method: 'POST',
    });
  }

  async deleteSeriesRule(ruleId: string): Promise<{ success: boolean; rule_id: string }> {
    return this.request(`/api/series-tracker/rules/${encodeURIComponent(ruleId)}`, {
      method: 'DELETE',
    });
  }

  async scanSeriesNow(payload?: {
    rule_id?: string;
    limit_per_chat?: number;
  }): Promise<{
    success: boolean;
    scanned_chats: number;
    global_hits?: number;
    matched: number;
    detections: import('@/types').TrackedEpisodeRelease[];
    last_sweep_at: number;
  }> {
    return this.request('/api/series-tracker/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
  }

  async triggerSeriesDetectionAction(
    detectionId: string,
    action: 'save_me' | 'download' | 'watched'
  ): Promise<{ success: boolean; detection: import('@/types').TrackedEpisodeRelease }> {
    return this.request(`/api/series-tracker/detections/${encodeURIComponent(detectionId)}/actions/${action}`, {
      method: 'POST',
    });
  }

  async deleteSeriesDetection(detectionId: string): Promise<{ success: boolean; detection_id: string }> {
    return this.request(`/api/series-tracker/detections/${encodeURIComponent(detectionId)}`, {
      method: 'DELETE',
    });
  }

  async clearWatchedSeriesDetections(ruleId?: string): Promise<{ success: boolean; cleared: number }> {
    const q = ruleId ? `?rule_id=${encodeURIComponent(ruleId)}` : '';
    return this.request(`/api/series-tracker/detections/clear-watched${q}`, {
      method: 'POST',
    });
  }
}

export const api = new ApiService();
