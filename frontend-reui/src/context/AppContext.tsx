import React, { createContext, useCallback, useMemo, useContext, useEffect, useRef, useState } from 'react';
import type { AuthStatus, ChatItem, TabType, TelemetryStats, ThemeType, UploadTask, V3UserProfile } from '@/types';
import type { ContextualErrorInfo } from '@/components/ErrorStateBanner';
import { api, ApiRequestError, toContextualError } from '@/services/api';
import { socketService } from '@/services/socket';

export interface ToastMessage {
  id: string;
  type: 'info' | 'success' | 'warning' | 'error';
  title?: string;
  message: string;
  count?: number;
}

interface AppContextValue {
  activeTab: TabType;
  setActiveTab: (tab: TabType) => void;
  authStatus: AuthStatus | null;
  refreshAuth: () => Promise<void>;
  isAuthModalOpen: boolean;
  setAuthModalOpen: (open: boolean) => void;
  v3User: V3UserProfile | null;
  isLocalNoAuth: boolean;
  refreshV3User: () => Promise<void>;
  isMultiTenantModalOpen: boolean;
  setMultiTenantModalOpen: (open: boolean) => void;
  isAuthLoading: boolean;
  authError: ContextualErrorInfo | null;
  selectedChat: ChatItem;
  setSelectedChat: (chat: ChatItem) => void;
  telemetry?: TelemetryStats | null;
  isSocketConnected: boolean;
  floodWait: { active: boolean; seconds: number; message?: string } | null;
  theme: ThemeType;
  setTheme: (theme: ThemeType) => void;
  toggleTheme: () => void;
  toasts: ToastMessage[];
  addToast: (toast: Omit<ToastMessage, 'id'>) => void;
  removeToast: (id: string) => void;
  uploadQueue: UploadTask[];
  setUploadQueue: React.Dispatch<React.SetStateAction<UploadTask[]>>;
}

const DEFAULT_CHAT: ChatItem = {
  id: 'me',
  name: 'Saved Messages (Personal Cloud)',
  type: 'saved_messages',
};

const AppContext = createContext<AppContextValue | undefined>(undefined);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [activeTab, setActiveTabState] = useState<TabType>(() => {
    try {
      const defaultSet = localStorage.getItem('tg_default_cinema_migrated');
      if (!defaultSet) {
        localStorage.setItem('tg_default_cinema_migrated', 'true');
        localStorage.setItem('tg_active_tab', 'cinema');
        return 'cinema';
      }
      const saved = localStorage.getItem('tg_active_tab') as TabType;
      if (saved && ['dashboard', 'uploader', 'sniffer', 'cinema', 'history', 'settings'].includes(saved)) {
        return saved;
      }
    } catch (err) {
      console.debug('Storage read unavailable for active tab:', err);
    }
    return 'cinema';
  });

  const setActiveTab = useCallback((tab: TabType) => {
    setActiveTabState(tab);
    try {
      localStorage.setItem('tg_active_tab', tab);
    } catch (err) {
      console.debug('Storage write unavailable for active tab:', err);
    }
  }, []);

  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [isAuthModalOpen, setAuthModalOpen] = useState(false);
  const [selectedChat, setSelectedChatState] = useState<ChatItem>(() => {
    try {
      const saved = localStorage.getItem('tg_selected_chat');
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === 'object' && parsed.id) {
          return parsed;
        }
      }
    } catch (err) {
      console.debug('Storage read unavailable for selected chat:', err);
    }
    return DEFAULT_CHAT;
  });
  const [isSocketConnected, setIsSocketConnected] = useState(false);
  const [floodWait, setFloodWait] = useState<{ active: boolean; seconds: number; message?: string } | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [uploadQueue, setUploadQueue] = useState<UploadTask[]>([]);
  const [theme, setThemeState] = useState<ThemeType>(() => {
    try {
      const saved = localStorage.getItem('tg_theme');
      if (saved === 'light' || saved === 'dark' || saved === 'cyber-emerald' || saved === 'crimson-neon') {
        return saved as ThemeType;
      }
    } catch (err) {
      console.debug('Storage read unavailable for theme:', err);
    }
    return 'cyber-emerald';
  });

  const toastHistoryRef = useRef<Map<string, { time: number; id: string; count: number; baseMessage: string; timer: ReturnType<typeof setTimeout> }>>(new Map());

  const setTheme = useCallback((nextTheme: ThemeType) => {
    setThemeState(nextTheme);
    try {
      localStorage.setItem('tg_theme', nextTheme);
    } catch (err) {
      console.debug('Storage write unavailable for theme:', err);
    }
  }, []);

  const removeToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
    for (const [k, entry] of toastHistoryRef.current.entries()) {
      if (entry.id === id) {
        clearTimeout(entry.timer);
        toastHistoryRef.current.delete(k);
        break;
      }
    }
  }, []);

  const addToast = useCallback((toast: Omit<ToastMessage, 'id'>) => {
    const now = Date.now();
    const key = `${toast.type}:${toast.title || ''}:${toast.message}`;
    const existing = toastHistoryRef.current.get(key);

    if (existing && now - existing.time < 2500) {
      existing.count += 1;
      existing.time = now;
      clearTimeout(existing.timer);
      existing.timer = setTimeout(() => {
        removeToast(existing.id);
      }, 4500);
      setToasts((prev) =>
        prev.map((t) =>
          t.id === existing.id
            ? {
                ...t,
                count: existing.count,
                message: `${existing.baseMessage} (${existing.count}x)`,
              }
            : t
        )
      );
      return;
    }

    if (toastHistoryRef.current.size > 40) {
      for (const [k, v] of toastHistoryRef.current.entries()) {
        if (now - v.time > 10000) {
          clearTimeout(v.timer);
          toastHistoryRef.current.delete(k);
        }
      }
    }

    const id = Math.random().toString(36).substring(2, 9);
    const timer = setTimeout(() => {
      removeToast(id);
    }, 4500);
    toastHistoryRef.current.set(key, {
      time: now,
      id,
      count: 1,
      baseMessage: toast.message,
      timer,
    });

    setToasts((prev) => {
      const trimmed = prev.length >= 2 ? prev.slice(prev.length - 1) : prev;
      return [...trimmed, { ...toast, id, count: 1 }];
    });
  }, [removeToast]);

  useEffect(() => {
    const toastHistory = toastHistoryRef.current;
    return () => {
      for (const entry of toastHistory.values()) {
        clearTimeout(entry.timer);
      }
      toastHistory.clear();
    };
  }, []);

  const setSelectedChat = useCallback((chat: ChatItem) => {
    setSelectedChatState(chat);
    try {
      localStorage.setItem('tg_selected_chat', JSON.stringify(chat));
    } catch (err) {
      console.debug('Storage write unavailable for selected chat:', err);
    }
  }, []);

  const toggleTheme = useCallback(() => {
    const nextTheme: ThemeType =
      theme === 'cyber-emerald'
        ? 'crimson-neon'
        : theme === 'crimson-neon'
        ? 'dark'
        : theme === 'dark'
        ? 'light'
        : 'cyber-emerald';
    setTheme(nextTheme);
  }, [theme, setTheme]);

  const prevThemeRef = useRef<ThemeType>(theme);

  useEffect(() => {
    const root = document.documentElement;
    const isSwitching = prevThemeRef.current !== theme;
    prevThemeRef.current = theme;
    let rafId = 0;

    if (isSwitching) {
      root.classList.add('theme-switching');
    }

    root.classList.remove('cyber-emerald', 'crimson-neon');
    if (theme === 'cyber-emerald') {
      root.classList.add('dark', 'cyber-emerald');
    } else if (theme === 'crimson-neon') {
      root.classList.add('dark', 'crimson-neon');
    } else if (theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }

    if (isSwitching) {
      void root.offsetHeight;
      rafId = window.requestAnimationFrame(() => {
        root.classList.remove('theme-switching');
      });
    }

    return () => {
      if (rafId) {
        window.cancelAnimationFrame(rafId);
        root.classList.remove('theme-switching');
      }
    };
  }, [theme]);



  const [v3User, setV3User] = useState<V3UserProfile | null>(null);
  const [isLocalNoAuth, setIsLocalNoAuth] = useState(false);
  const [isMultiTenantModalOpen, setMultiTenantModalOpen] = useState(false);
  const [isAuthLoading, setIsAuthLoading] = useState(true);
  const [authError, setAuthError] = useState<ContextualErrorInfo | null>(null);
  const wasUnauthedRef = useRef(false);

  const refreshAuth = useCallback(async () => {
    try {
      const status = await api.getAuthStatus();
      setAuthStatus(status);
      if (status?.authenticated && wasUnauthedRef.current) {
        wasUnauthedRef.current = false;
        socketService.refreshConnection();
      } else if (!status?.authenticated) {
        wasUnauthedRef.current = true;
      }
    } catch (e) {
      console.debug('Auth check failed:', e);
      wasUnauthedRef.current = true;
      setAuthStatus({ authenticated: false });
    }
  }, []);

  const refreshV3User = useCallback(async () => {
    setAuthError(null);
    try {
      const devStatus = await api.getDeviceAuthStatus();
      const storedToken = api.getStoredToken();
      const shouldProbeV3 = Boolean(devStatus.has_v3_session) || storedToken.length === 64;

      if (shouldProbeV3) {
        try {
          const me = await api.v3GetMe();
          setV3User(me);
          setIsLocalNoAuth(false);
          if (wasUnauthedRef.current) {
            wasUnauthedRef.current = false;
            socketService.refreshConnection();
          }
          await refreshAuth();
          return;
        } catch (v3Err) {
          console.debug('V3 session probe unavailable:', v3Err);
          setV3User(null);
        }
      } else {
        setV3User(null);
      }

      if (devStatus.is_loopback && !devStatus.auth_required && devStatus.authenticated) {
        setIsLocalNoAuth(true);
        await refreshAuth();
      } else {
        wasUnauthedRef.current = true;
        setIsLocalNoAuth(false);
        setAuthStatus({ authenticated: false });
      }
    } catch (outerErr) {
      // Fallback to direct v3 check if device status endpoint is temporarily unreachable
      try {
        const me = await api.v3GetMe();
        setV3User(me);
        setIsLocalNoAuth(false);
        await refreshAuth();
      } catch (fallbackErr) {
        setV3User(null);
        setIsLocalNoAuth(false);
        setAuthStatus({ authenticated: false });
        const errObj = fallbackErr || outerErr;
        const isExpectedAuthMiss = errObj instanceof ApiRequestError && (errObj.status === 401 || errObj.status === 403);
        if (!isExpectedAuthMiss) {
          setAuthError(
            toContextualError(
              outerErr ?? fallbackErr,
              'Session Boot Check',
              'Unable to reach TG Power Suite backend during initialization.'
            )
          );
        }
      }
    } finally {
      setIsAuthLoading(false);
    }
  }, [refreshAuth]);

  const addToastRef = useRef(addToast);
  const refreshV3UserRef = useRef(refreshV3User);
  useEffect(() => {
    addToastRef.current = addToast;
  }, [addToast]);
  useEffect(() => {
    refreshV3UserRef.current = refreshV3User;
  }, [refreshV3User]);

  // Socket & initial data load
  useEffect(() => {
    socketService.init();

    const unsubConn = socketService.onConnectionChange(setIsSocketConnected);
    const unsubFloodWait = socketService.onFloodWait((fw) => {
      setFloodWait(fw.active ? fw : null);
    });

    // Listen for queue updates from socket
    const unsubQueue = socketService.onQueueSnapshot((tasks) => {
      if (Array.isArray(tasks) && tasks.length > 0) {
        setUploadQueue((prevQueue) => {
          const taskMap = new Map(prevQueue.map((t) => [t.id, t]));
          tasks.forEach((st: any) => {
            const existing = taskMap.get(st.task_id || st.id);
            if (existing) {
              taskMap.set(existing.id, {
                ...existing,
                status: st.status || existing.status,
                progress: st.progress !== undefined ? st.progress : existing.progress,
                speed: st.speed || existing.speed,
                eta: st.eta || existing.eta,
                currentPart: st.current_part || existing.currentPart,
                totalParts: st.total_parts || existing.totalParts,
              });
            }
          });
          return Array.from(taskMap.values());
        });
      }
    });

    const unsubProgress = socketService.onUploadProgress((data) => {
      if (!data || !data.task_id) return;
      setUploadQueue((prevQueue) =>
        prevQueue.map((t) => {
          if (t.id === data.task_id) {
            return {
              ...t,
              progress: data.progress ?? t.progress,
              uploadedBytes: data.uploaded_bytes ?? t.uploadedBytes,
              fileSize: data.total_bytes ?? t.fileSize,
              speed: data.speed ?? t.speed,
              eta: data.eta ?? t.eta,
              currentPart: data.current_part ?? t.currentPart,
              totalParts: data.total_parts ?? t.totalParts,
              status: data.status ?? 'uploading',
            };
          }
          return t;
        })
      );
    });

    const unsubSeries = socketService.onSeriesEpisode((ev) => {
      addToastRef.current({
        type: ev.is_upgrade ? 'info' : 'success',
        title: ev.title || (ev.is_upgrade ? 'Episode Quality Upgraded' : 'New Episode Detected'),
        message: ev.message || `${ev.rule?.title || 'Show'} ${ev.detection?.episode_label || ''} ready`,
      });
    });

    const initTimer = setTimeout(() => {
      void refreshV3UserRef.current();
    }, 0);

    return () => {
      clearTimeout(initTimer);
      unsubConn();
      unsubFloodWait();
      unsubQueue();
      unsubProgress();
      unsubSeries();
    };
  }, []);

  const contextValue = useMemo<AppContextValue>(
    () => ({
      activeTab,
      setActiveTab,
      authStatus,
      refreshAuth,
      isAuthModalOpen,
      setAuthModalOpen,
      v3User,
      isLocalNoAuth,
      refreshV3User,
      isMultiTenantModalOpen,
      setMultiTenantModalOpen,
      isAuthLoading,
      authError,
      selectedChat,
      setSelectedChat,
      telemetry: null,
      isSocketConnected,
      floodWait,
      theme,
      setTheme,
      toggleTheme,
      toasts,
      addToast,
      removeToast,
      uploadQueue,
      setUploadQueue,
    }),
    [
      activeTab,
      setActiveTab,
      authStatus,
      refreshAuth,
      isAuthModalOpen,
      v3User,
      isLocalNoAuth,
      refreshV3User,
      isMultiTenantModalOpen,
      isAuthLoading,
      authError,
      selectedChat,
      setSelectedChat,
      isSocketConnected,
      floodWait,
      theme,
      setTheme,
      toggleTheme,
      toasts,
      addToast,
      removeToast,
      uploadQueue,
    ]
  );

  return (
    <AppContext.Provider value={contextValue}>
      {children}
    </AppContext.Provider>
  );
};

// oxlint-disable-next-line react/only-export-components
export const useApp = () => {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error('useApp must be used within an AppProvider');
  }
  return context;
};
