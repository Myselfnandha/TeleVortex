import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { ChatItem, CinemaVideo } from '@/types';
import { api } from '@/services/api';
import { useApp } from '@/context/AppContext';
import type { TelegramTargetInfo } from '@/lib/linkUtils';
import { chatSyncStore, useSyncedDialogs } from '@/services/chatSyncStore';
import { useMediaQuery } from '@/lib/useMediaQuery';
import { readStorage, writeStorage } from '@/lib/clipboard';
import { DockedTelegramChat } from '@/components/DockedTelegramChat';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { ErrorStateBanner } from '@/components/ErrorStateBanner';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Bookmark,
  Bot,
  Check,
  ChevronRight,
  Compass,
  Hash,
  Loader2,
  MessageSquare,
  PanelLeftClose,
  Pin,
  RefreshCw,
  Search,
  Send,
  User,
  Users,
} from 'lucide-react';

interface DockedChannelPickerProps {
  selectedChat?: ChatItem;
  selectedChatId?: string | number;
  onSelect: (chat: ChatItem) => void;
  onClose?: () => void;
  onPlayVideo?: (video: CinemaVideo, forceBrowser?: boolean) => void;
  onPlayVlc?: (video: CinemaVideo) => void;
}

const DOCK_WIDTH_STORAGE_KEY = 'cinema_channel_dock_width';
const MIN_DOCK_WIDTH = 240;
const MAX_DOCK_WIDTH = 520;
const EXPANDED_DOCK_WIDTH = 440;

const readStoredDockWidth = (): number | null => {
  const raw = readStorage(DOCK_WIDTH_STORAGE_KEY, '');
  if (!raw) return null;
  const parsed = Number(raw);
  if (Number.isFinite(parsed) && parsed >= MIN_DOCK_WIDTH && parsed <= MAX_DOCK_WIDTH) {
    return parsed;
  }
  return null;
};

export const DockedChannelPicker: React.FC<DockedChannelPickerProps> = ({
  selectedChat,
  selectedChatId,
  onSelect,
  onClose,
  onPlayVideo,
  onPlayVlc,
}) => {
  const { addToast } = useApp();
  const { dialogs: syncedDialogs } = useSyncedDialogs();
  const [localChatsFallback, setLocalChatsFallback] = useState<ChatItem[]>([]);
  const chats = syncedDialogs.length > 0 ? syncedDialogs : localChatsFallback;
  const setChats = useCallback(
    (updater: ChatItem[] | ((prev: ChatItem[]) => ChatItem[])) => {
      if (typeof updater === 'function') {
        const next = updater(chatSyncStore.getDialogs());
        chatSyncStore.setDialogs(next);
        setLocalChatsFallback(next);
      } else {
        chatSyncStore.setDialogs(updater);
        setLocalChatsFallback(updater);
      }
    },
    []
  );
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'all' | 'channel' | 'user' | 'group' | 'bot' | 'saved' | 'contact'>('all');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [resolvingTarget, setResolvingTarget] = useState(false);
  const [resolveError, setResolveError] = useState<string | null>(null);
  const [activeConversation, setActiveConversation] = useState<ChatItem | null>(null);
  const [pendingJumpTarget, setPendingJumpTarget] = useState<{
    chatId: string | number;
    messageId: number;
    nonce: number;
  } | null>(null);
  const [isExpanded, setIsExpanded] = useState(false);
  const [customWidth, setCustomWidth] = useState<number | null>(readStoredDockWidth);
  const [isResizing, setIsResizing] = useState(false);

  const asideRef = useRef<HTMLElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const triggerElementRef = useRef<HTMLElement | null>(null);
  const dragCleanupRef = useRef<(() => void) | null>(null);
  const isDesktop = useMediaQuery('(min-width: 1024px)');
  const isMobileOverlay = !isDesktop && Boolean(onClose);

  useEffect(() => {
    return () => {
      dragCleanupRef.current?.();
      dragCleanupRef.current = null;
    };
  }, []);

  useEffect(() => {
    // Only engage focus trapping/restoration when rendered as mobile/tablet overlay (< 1024px)
    if (!isMobileOverlay) return;

    triggerElementRef.current = (document.activeElement && document.activeElement !== document.body)
      ? (document.activeElement as HTMLElement)
      : document.querySelector<HTMLElement>('button[aria-label="Open Channels & Chats Sidebar"]');

    // Focus initial element inside drawer
    const timer = setTimeout(() => {
      if (searchInputRef.current) {
        searchInputRef.current.focus();
      } else if (asideRef.current) {
        const firstFocusable = asideRef.current.querySelector<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
        );
        firstFocusable?.focus();
      }
    }, 50);

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose?.();
        return;
      }

      if (e.key === 'Tab' && asideRef.current) {
        const focusable = Array.from(asideRef.current.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )).filter((el) => el.offsetParent !== null || el.getClientRects().length > 0);
        if (focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];

        if (!asideRef.current.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
          return;
        }

        if (e.shiftKey) {
          if (document.activeElement === first) {
            e.preventDefault();
            last.focus();
          }
        } else {
          if (document.activeElement === last) {
            e.preventDefault();
            first.focus();
          }
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    let restoreTimer: ReturnType<typeof setTimeout> | null = null;
    return () => {
      clearTimeout(timer);
      if (restoreTimer) clearTimeout(restoreTimer);
      window.removeEventListener('keydown', handleKeyDown);
      restoreTimer = setTimeout(() => {
        const btn = (triggerElementRef.current && triggerElementRef.current.isConnected)
          ? triggerElementRef.current
          : document.querySelector<HTMLElement>('button[aria-label="Open Channels & Chats Sidebar"]');
        btn?.focus();
      }, 80);
    };
  }, [isMobileOverlay, onClose]);

  const loadChats = useCallback(async (forceRefresh = false) => {
    setLoading(true);
    setLoadError(null);
    const fetchStartedAt = Date.now();
    try {
      const data = await api.getChats(forceRefresh);
      chatSyncStore.setDialogs(data, fetchStartedAt);
      setLocalChatsFallback(chatSyncStore.getDialogs());
    } catch (e: any) {
      setLoadError(e?.message || 'Failed to load chats.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    chatSyncStore.ensureStarted();
    void (async () => {
      if (!active) return;
      setLoading(true);
      setLoadError(null);
      const fetchStartedAt = Date.now();
      try {
        const data = await api.getChats(false);
        if (active) {
          chatSyncStore.setDialogs(data, fetchStartedAt);
          setLocalChatsFallback(chatSyncStore.getDialogs());
        }
      } catch (e: any) {
        if (active) setLoadError(e?.message || 'Failed to load chats.');
      } finally {
        if (active) setLoading(false);
      }
    })();

    return () => {
      active = false;
    };
  }, []);

  const persistWidth = useCallback((width: number | null) => {
    setCustomWidth(width);
    if (width === null) {
      writeStorage(DOCK_WIDTH_STORAGE_KEY, '');
    } else {
      writeStorage(DOCK_WIDTH_STORAGE_KEY, String(width));
    }
  }, []);

  const getMaxAllowedWidth = () => {
    const rightDockWidth = document.getElementById('continue-watching-dock')?.getBoundingClientRect().width || 0;
    return Math.max(
      MIN_DOCK_WIDTH,
      Math.min(MAX_DOCK_WIDTH, window.innerWidth - rightDockWidth - 420)
    );
  };

  const handleResizePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDesktop || !asideRef.current) return;
    e.preventDefault();
    dragCleanupRef.current?.();
    const startX = e.clientX;
    const startWidth = asideRef.current.getBoundingClientRect().width;
    setIsResizing(true);

    const maxAllowedForViewport = getMaxAllowedWidth();

    const handlePointerMove = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX;
      const nextWidth = Math.round(
        Math.max(MIN_DOCK_WIDTH, Math.min(maxAllowedForViewport, startWidth + delta))
      );
      setCustomWidth(nextWidth);
    };

    const cleanupDrag = () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
      window.removeEventListener('pointercancel', handlePointerUp);
      dragCleanupRef.current = null;
    };

    const handlePointerUp = (upEvent: PointerEvent) => {
      cleanupDrag();
      setIsResizing(false);

      const delta = upEvent.clientX - startX;
      const finalWidth = Math.round(
        Math.max(MIN_DOCK_WIDTH, Math.min(maxAllowedForViewport, startWidth + delta))
      );
      persistWidth(finalWidth);
    };

    dragCleanupRef.current = cleanupDrag;
    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    window.addEventListener('pointercancel', handlePointerUp);
  };

  const handleResizeKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!isDesktop || !asideRef.current) return;
    const current = customWidth ?? Math.round(asideRef.current.getBoundingClientRect().width);
    const maxAllowed = getMaxAllowedWidth();
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      persistWidth(Math.min(maxAllowed, current + 20));
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      persistWidth(Math.max(MIN_DOCK_WIDTH, current - 20));
    } else if (e.key === 'Home') {
      e.preventDefault();
      persistWidth(null);
      setIsExpanded(false);
    }
  };

  const filteredChats = chats.filter((c) => {
    const matchesSearch =
      c.name.toLowerCase().includes(search.toLowerCase()) ||
      (c.username && c.username.toLowerCase().includes(search.toLowerCase()));

    if (!matchesSearch) return false;
    if (unreadOnly && !(c.unread_count && c.unread_count > 0)) return false;

    if (filter === 'all') {
      if (search.trim()) return true;
      return c.type !== 'contact' && !c.is_contact;
    }
    if (filter === 'saved') return c.type === 'saved_messages';
    if (filter === 'channel') return c.type === 'channel' || c.type === 'supergroup';
    if (filter === 'user') return c.type === 'user';
    if (filter === 'group') return c.type === 'group' || c.type === 'supergroup';
    if (filter === 'bot') return c.type === 'bot';
    if (filter === 'contact') return c.type === 'contact' || Boolean(c.is_contact);

    return true;
  });

  const looksLikeTelegramHandle =
    /^(?:@|(?:https?:\/\/)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)\/|tg:\/\/)/i.test(search.trim());

  const handleOpenChat = (chat: ChatItem) => {
    setPendingJumpTarget(null);
    onSelect(chat);
    setActiveConversation(chat);
  };

  const handleResolveAndOpen = useCallback(
    async (query: string, join = false, targetMeta?: TelegramTargetInfo): Promise<boolean> => {
      const clean = query.trim();
      if (!clean) return false;
      setResolvingTarget(true);
      setResolveError(null);
      try {
        const res = await api.resolveChat(clean, join);
        if (res?.chat) {
          setChats((prev) => {
            if (prev.some((c) => String(c.id) === String(res.chat.id))) return prev;
            return [res.chat, ...prev];
          });
          const targetMsgId = res.message_id ?? targetMeta?.messageId;
          if (targetMsgId && targetMsgId > 0) {
            setPendingJumpTarget({
              chatId: res.chat.id,
              messageId: targetMsgId,
              nonce: Date.now(),
            });
          } else {
            setPendingJumpTarget(null);
          }
          setActiveConversation(res.chat);
          onSelect(res.chat);
          return true;
        }
        return false;
      } catch (err: any) {
        const errMsg = err?.message || `Could not open ${clean}`;
        setResolveError(errMsg);
        addToast({ type: 'error', title: 'Could Not Open Link', message: errMsg });
        return false;
      } finally {
        setResolvingTarget(false);
      }
    },
    [addToast, onSelect, setChats]
  );

  const handleChatRead = useCallback((chatId: string | number) => {
    chatSyncStore.markDialogUnreadZero(chatId);
    setActiveConversation((cur) =>
      cur && String(cur.id) === String(chatId) && cur.unread_count
        ? { ...cur, unread_count: 0 }
        : cur
    );
  }, []);

  const getChatIcon = (type: ChatItem['type']) => {
    switch (type) {
      case 'saved_messages':
        return <Bookmark className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400" />;
      case 'channel':
        return <Hash className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />;
      case 'supergroup':
      case 'group':
        return <Users className="w-3.5 h-3.5 text-violet-600 dark:text-violet-400" />;
      case 'bot':
        return <Bot className="w-3.5 h-3.5 text-cyan-600 dark:text-cyan-400" />;
      case 'user':
        return <MessageSquare className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" />;
      case 'contact':
        return <User className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />;
      default:
        return <MessageSquare className="w-3.5 h-3.5 text-muted-foreground" />;
    }
  };

  const desktopWidthClasses =
    isExpanded && activeConversation
      ? 'static z-auto w-[420px] min-w-[320px] max-w-[500px] p-0 bg-transparent shadow-none'
      : 'static z-auto w-[21%] min-w-[240px] max-w-[310px] p-0 bg-transparent shadow-none';

  const desktopInlineStyle: React.CSSProperties | undefined =
    isDesktop && customWidth !== null && !(isExpanded && activeConversation)
      ? { width: `${customWidth}px`, minWidth: `${MIN_DOCK_WIDTH}px`, maxWidth: `${MAX_DOCK_WIDTH}px` }
      : undefined;

  return (
    <>
      {/* Mobile/Tablet Backdrop */}
      {onClose && (
        <div
          className="fixed inset-0 bg-black/60 backdrop-blur-xs z-40 lg:hidden"
          onClick={onClose}
          aria-hidden="true"
        />
      )}

      <aside
        id="telegram-chat-dock"
        ref={asideRef}
        role={isMobileOverlay ? 'dialog' : undefined}
        aria-modal={isMobileOverlay ? 'true' : undefined}
        aria-label="Channels & Chats Drawer"
        style={desktopInlineStyle}
        className={`${
          isDesktop
            ? desktopWidthClasses
            : 'fixed inset-y-0 left-0 z-50 w-[88vw] max-w-[380px] p-2 bg-background/95 backdrop-blur-xl shadow-2xl'
        } shrink-0 h-full flex flex-col min-h-0 transition-none animate-in slide-in-from-left-3 duration-200 ${
          isResizing ? 'select-none' : ''
        }`}
      >
        <div className="relative h-full flex flex-col min-h-0 p-2 rounded-xl border border-border/70 bg-card/85 backdrop-blur-xl shadow-xs space-y-1.5">
          {activeConversation ? (
            <ErrorBoundary
              compact
              context={`Telegram Chat (${activeConversation.name})`}
              onReset={() => setActiveConversation(null)}
            >
              <DockedTelegramChat
                key={String(activeConversation.id)}
                chat={activeConversation}
                allChats={chats}
                onBackToChats={() => {
                  setPendingJumpTarget(null);
                  setActiveConversation(null);
                }}
                onClose={isMobileOverlay ? onClose : undefined}
                onPlayVideo={onPlayVideo}
                onPlayVlc={onPlayVlc}
                onChatRead={handleChatRead}
                onOpenTargetChat={(target, meta) => handleResolveAndOpen(target, false, meta)}
                jumpToTarget={pendingJumpTarget}
                isOpeningTarget={resolvingTarget}
                isExpanded={isExpanded}
                onToggleExpand={() => {
                  setIsExpanded((v) => !v);
                  if (!isExpanded && customWidth !== null && customWidth < EXPANDED_DOCK_WIDTH) {
                    persistWidth(null);
                  }
                }}
                showExpandControl={isDesktop}
              />
            </ErrorBoundary>
          ) : (
            <>
              {/* Unified Telegram Chats Header */}
              <div className="flex items-center justify-between pb-1.5 border-b border-border/50 shrink-0 px-0.5">
                <div className="flex items-center gap-1.5 min-w-0">
                  <Send className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
                  <h3 className="text-xs font-semibold text-foreground truncate">Telegram Chats</h3>
                  <Badge variant="outline" className="text-[10px] h-4 px-1.5 border-primary/30 text-primary bg-primary/10 font-mono shrink-0">
                    {filteredChats.length}
                  </Badge>
                </div>
                <div className="flex items-center gap-0.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setUnreadOnly((v) => !v)}
                    aria-pressed={unreadOnly}
                    title={unreadOnly ? 'Showing unread chats only' : 'Filter unread chats'}
                    className={`h-7 px-1.5 rounded-md text-[10px] font-semibold transition-colors cursor-pointer ${
                      unreadOnly
                        ? 'bg-primary/15 text-primary border border-primary/30'
                        : 'text-muted-foreground hover:text-foreground hover:bg-muted/60'
                    }`}
                  >
                    Unread
                  </button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => loadChats(true)}
                    disabled={loading}
                    aria-label="Refresh dialogs"
                    className="h-7 w-7 p-0 text-muted-foreground hover:text-foreground cursor-pointer"
                    title="Refresh dialogs"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
                  </Button>
                  {isMobileOverlay && onClose && (
                    <button
                      type="button"
                      onClick={onClose}
                      className="p-1.5 min-w-[36px] min-h-[36px] sm:min-w-[28px] sm:min-h-[28px] flex items-center justify-center rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/60 transition-colors cursor-pointer"
                      title="Close Telegram Chat Dock (Ctrl+B)"
                      aria-label="Close channels sidebar"
                    >
                      <PanelLeftClose className="w-4 h-4" />
                    </button>
                  )}
                </div>
              </div>

              <div className="relative shrink-0">
                <Search className="w-3 h-3 absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" />
                <Input
                  ref={searchInputRef}
                  aria-label="Search chats and channels"
                  placeholder="Search chats, @user, or t.me link..."
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    if (resolveError) setResolveError(null);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && looksLikeTelegramHandle) {
                      e.preventDefault();
                      void handleResolveAndOpen(search, false);
                    }
                  }}
                  className="pl-7 h-7 text-xs bg-background/60"
                />
              </div>

              {looksLikeTelegramHandle && (
                <button
                  type="button"
                  disabled={resolvingTarget}
                  onClick={() => void handleResolveAndOpen(search, false)}
                  className="w-full px-2 py-1.5 rounded-lg bg-sky-500/10 hover:bg-sky-500/20 border border-sky-500/30 text-[11px] font-medium text-sky-600 dark:text-sky-400 flex items-center justify-between gap-2 cursor-pointer shrink-0"
                >
                  <span className="flex items-center gap-1.5 truncate">
                    {resolvingTarget ? (
                      <Loader2 className="w-3 h-3 animate-spin shrink-0" />
                    ) : (
                      <Compass className="w-3 h-3 shrink-0" />
                    )}
                    <span className="truncate">Open {search.trim()} in Telegram</span>
                  </span>
                  <ChevronRight className="w-3 h-3 shrink-0" />
                </button>
              )}

              {resolveError && (
                <p className="text-[10px] text-destructive px-1 shrink-0">{resolveError}</p>
              )}

              <div className="flex items-center gap-1 flex-wrap pb-0.5 shrink-0">
                {(
                  [
                    { id: 'all', label: 'All' },
                    { id: 'channel', label: 'Channels' },
                    { id: 'user', label: 'Chats' },
                    { id: 'group', label: 'Groups' },
                    { id: 'bot', label: 'Bots' },
                    { id: 'saved', label: 'Saved' },
                    { id: 'contact', label: 'Contacts' },
                  ] as const
                ).map((tab) => (
                  <button
                    type="button"
                    key={tab.id}
                    onClick={() => setFilter(tab.id)}
                    className={`text-[11px] px-2 py-0.5 min-h-[28px] rounded-full whitespace-nowrap transition-colors cursor-pointer flex items-center justify-center shrink-0 ${
                      filter === tab.id
                        ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                        : 'bg-muted/50 text-muted-foreground hover:text-foreground hover:bg-muted font-medium'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="flex-1 min-h-0 overflow-y-auto space-y-1 pr-1 scrollbar-thin cinema-scroll-smooth">
                {loadError && chats.length === 0 ? (
                  <div className="p-2">
                    <ErrorStateBanner
                      compact
                      error={{
                        title: 'Dialogs Unavailable',
                        message: loadError,
                        context: 'Telegram Chat Dock',
                        endpoint: 'GET /api/chats',
                      }}
                      onRetry={() => void loadChats(true)}
                    />
                  </div>
                ) : loading && chats.length === 0 ? (
                  <div className="p-8 text-center text-xs text-muted-foreground space-y-2.5">
                    <RefreshCw className="w-4 h-4 mx-auto animate-spin text-primary" />
                    <div className="w-32 h-1 mx-auto rounded-full bg-muted overflow-hidden">
                      <div className="h-full bg-primary rounded-full tg-progress-indeterminate" />
                    </div>
                    <div>Loading channels...</div>
                  </div>
                ) : filteredChats.length === 0 ? (
                  <div className="p-6 text-center text-xs text-muted-foreground">
                    No matching channels found.
                  </div>
                ) : (
                  filteredChats.map((chat) => {
                    const currentId = selectedChat?.id ?? selectedChatId;
                    const isSelected =
                      String(chat.id) === String(currentId) ||
                      ((currentId === 'me' || currentId === 'self') && chat.type === 'saved_messages') ||
                      String(chat.id).replace(/^-100/, '').replace(/^-/, '') === String(currentId).replace(/^-100/, '').replace(/^-/, '');
                    return (
                      <button
                        key={chat.id}
                        type="button"
                        onClick={() => handleOpenChat(chat)}
                        className={`group w-full text-left p-1.5 rounded-lg flex items-center justify-between gap-2 transition-all cursor-pointer ${
                          isSelected
                            ? 'bg-primary/15 text-foreground border-l-2 border-primary shadow-2xs'
                            : 'hover:bg-accent/50 text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <div className="relative w-7 h-7 rounded-full bg-accent flex items-center justify-center shrink-0 overflow-hidden">
                            {getChatIcon(chat.type)}
                            {chat.photo_url && (
                              <img
                                src={chat.photo_url}
                                alt=""
                                className="absolute inset-0 w-full h-full object-cover"
                                onError={(e) => {
                                  (e.currentTarget as HTMLElement).style.display = 'none';
                                }}
                              />
                            )}
                          </div>
                          <div className="min-w-0">
                            <div className="text-xs font-medium truncate flex items-center gap-1">
                              <span className={isSelected ? 'text-primary font-semibold' : 'text-foreground'}>
                                {chat.name}
                              </span>
                              {chat.pinned && <Pin className="w-2.5 h-2.5 text-muted-foreground rotate-45 shrink-0" />}
                              {chat.type === 'bot' && (
                                <Badge variant="outline" className="text-[10px] px-1 py-0 h-3.5 border-cyan-500/40 text-cyan-700 dark:text-cyan-400 bg-cyan-500/15 font-semibold tracking-wide">
                                  BOT
                                </Badge>
                              )}
                            </div>
                            <div className="text-[11px] text-muted-foreground truncate">
                              {chat.username ? `@${chat.username}` : chat.type === 'user' ? 'Direct Chat' : chat.type === 'contact' ? 'Contact' : chat.type.replace('_', ' ')}
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-1 shrink-0">
                          {chat.unread_count && chat.unread_count > 0 ? (
                            <Badge variant="secondary" className="text-[9px] h-4 px-1">
                              {chat.unread_count}
                            </Badge>
                          ) : null}
                          {isSelected && <Check className="w-3.5 h-3.5 text-primary" />}
                          <ChevronRight className="w-3 h-3 text-muted-foreground/60 opacity-0 group-hover:opacity-100 transition-opacity" />
                        </div>
                      </button>
                    );
                  })
                )}
              </div>
            </>
          )}

          {/* Desktop Drag-to-Resize Handle */}
          {isDesktop && (
            <div
              role="separator"
              tabIndex={0}
              aria-orientation="vertical"
              aria-label="Resize Telegram chat dock"
              aria-valuemin={MIN_DOCK_WIDTH}
              aria-valuemax={MAX_DOCK_WIDTH}
              aria-valuenow={customWidth ?? undefined}
              onPointerDown={handleResizePointerDown}
              onDoubleClick={() => {
                setIsExpanded(false);
                persistWidth(null);
              }}
              onKeyDown={handleResizeKeyDown}
              title="Drag to resize chat dock (double-click to reset)"
              className="hidden lg:flex items-center justify-center absolute top-2 bottom-2 -right-2 w-2.5 cursor-col-resize group z-20 focus:outline-none"
            >
              <div
                className={`w-0.5 h-10 rounded-full transition-all ${
                  isResizing
                    ? 'bg-sky-400 h-16 shadow-[0_0_8px_rgba(56,189,248,0.6)]'
                    : 'bg-border/60 group-hover:bg-sky-400/80 group-hover:h-14 group-focus-visible:bg-sky-400'
                }`}
              />
            </div>
          )}
        </div>
      </aside>
    </>
  );
};
