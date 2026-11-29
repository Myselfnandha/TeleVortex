import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/context/AppContext';
import type { TabType } from '@/types';
import { api } from '@/services/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Clapperboard,
  Download,
  Flame,
  LogOut,
  Moon,
  Radio,
  Send,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  User,
} from 'lucide-react';

export const Header: React.FC = () => {
  const {
    activeTab,
    setActiveTab,
    authStatus,
    setAuthModalOpen,
    theme,
    toggleTheme,
    uploadQueue,
    v3User,
    isLocalNoAuth,
    setMultiTenantModalOpen,
    refreshV3User,
  } = useApp();

  const [installPrompt, setInstallPrompt] = useState<any>(null);

  useEffect(() => {
    const handleBeforeInstall = (e: any) => {
      e.preventDefault();
      setInstallPrompt(e);
    };
    window.addEventListener('beforeinstallprompt', handleBeforeInstall);
    return () => window.removeEventListener('beforeinstallprompt', handleBeforeInstall);
  }, []);

  const handleInstallApp = async () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    const result = await installPrompt.userChoice;
    if (result.outcome === 'accepted') {
      setInstallPrompt(null);
    }
  };

  const activeUploadsCount = uploadQueue.filter(
    (t) => t.status === 'uploading' || t.status === 'streaming' || t.status === 'queued'
  ).length;

  const normalizedTab: TabType =
    activeTab === 'uploader' || activeTab === 'sniffer' || activeTab === 'history'
      ? 'dashboard'
      : activeTab;

  const tabs: { id: TabType; label: string; icon: React.ReactNode; shortcut: string; badge?: React.ReactNode }[] = useMemo(
    () => [
      {
        id: 'cinema',
        label: 'Cinema',
        icon: <Clapperboard className="w-4 h-4" />,
        shortcut: '1',
      },
      {
        id: 'dashboard',
        label: 'Dashboard',
        icon: <Radio className="w-4 h-4" />,
        shortcut: '2',
        badge:
          activeUploadsCount > 0 ? (
            <span className="w-5 h-5 rounded-full bg-primary text-primary-foreground text-[10px] font-bold flex items-center justify-center animate-in zoom-in">
              {activeUploadsCount}
            </span>
          ) : null,
      },
      {
        id: 'settings',
        label: 'Settings',
        icon: <Settings className="w-4 h-4" />,
        shortcut: '3',
      },
    ],
    [activeUploadsCount]
  );

  const navRef = useRef<HTMLElement | null>(null);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [indicator, setIndicator] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  });

  const updateIndicator = useCallback(() => {
    const activeEl = tabRefs.current[normalizedTab];
    if (activeEl && navRef.current) {
      setIndicator({
        left: activeEl.offsetLeft,
        width: activeEl.offsetWidth,
        ready: true,
      });
      activeEl.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' });
    }
  }, [normalizedTab]);

  useLayoutEffect(() => {
    updateIndicator();
    const timer = setTimeout(updateIndicator, 50);
    window.addEventListener('resize', updateIndicator);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('resize', updateIndicator);
    };
  }, [updateIndicator]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        !target ||
        target.tagName === 'INPUT' ||
        target.tagName === 'TEXTAREA' ||
        target.tagName === 'SELECT' ||
        target.isContentEditable ||
        Boolean(target.closest('[role="dialog"]')) ||
        Boolean(document.querySelector('[role="dialog"]')) ||
        e.metaKey ||
        e.ctrlKey
      ) {
        return;
      }

      const num = parseInt(e.key, 10);
      if (num >= 1 && num <= tabs.length) {
        e.preventDefault();
        setActiveTab(tabs[num - 1].id);
        return;
      }

      if (e.altKey && e.key === 'ArrowLeft') {
        e.preventDefault();
        const currentIdx = tabs.findIndex((t) => t.id === normalizedTab);
        const prevIdx = (currentIdx - 1 + tabs.length) % tabs.length;
        setActiveTab(tabs[prevIdx].id);
      } else if (e.altKey && e.key === 'ArrowRight') {
        e.preventDefault();
        const currentIdx = tabs.findIndex((t) => t.id === normalizedTab);
        const nextIdx = (currentIdx + 1) % tabs.length;
        setActiveTab(tabs[nextIdx].id);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [normalizedTab, setActiveTab, tabs]);

  return (
    <header className="sticky top-0 z-40 w-full border-b border-border/60 bg-card/85 backdrop-blur-xl transition-all shrink-0">
      <div className="w-full px-3 sm:px-6 lg:px-8 h-13 sm:h-14 flex items-center justify-between gap-2 sm:gap-3">
        {/* Brand Section */}
        <button
          type="button"
          onClick={() => setActiveTab('cinema')}
          className="flex items-center gap-2 sm:gap-2.5 min-w-0 shrink cursor-pointer text-left rounded-lg focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
          title="Go to Cinema"
        >
          <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-sky-500 to-emerald-500 flex items-center justify-center shadow-md shadow-sky-500/20 text-white transition-transform hover:scale-105 shrink-0">
            <Send className="w-4 h-4 -rotate-12 translate-x-px" />
          </div>
          <div className="flex items-center gap-1.5 sm:gap-2 min-w-0">
            <span className="font-bold text-xs sm:text-sm tracking-tight text-foreground truncate">TG Power Suite</span>
            <Badge variant="outline" className="text-[10px] px-1.5 py-0 h-4 border-primary/35 text-primary bg-primary/10 shrink-0">
              PRO
            </Badge>
          </div>
        </button>

        {/* Slidable ReUI Navigation Quick Access */}
        <div className="hidden md:flex items-center max-w-full overflow-hidden">
          <nav
            ref={navRef}
            role="tablist"
            aria-label="Main Navigation"
            className="relative flex items-center gap-1 p-1 rounded-2xl bg-muted/40 border border-border/60 backdrop-blur-md overflow-x-auto scrollbar-none scroll-smooth shadow-inner"
          >
            {/* Smooth Slidable Pill Indicator */}
            <div
              aria-hidden="true"
              className={`absolute top-1 bottom-1 rounded-xl bg-background border border-border/70 shadow-sm shadow-black/10 transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] pointer-events-none ${
                indicator.ready ? 'opacity-100' : 'opacity-0'
              }`}
              style={{
                transform: `translateX(${indicator.left}px)`,
                width: `${indicator.width}px`,
              }}
            />

            {tabs.map((tab) => {
              const isActive = normalizedTab === tab.id;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[tab.id] = el;
                  }}
                  role="tab"
                  aria-selected={isActive}
                  aria-label={`${tab.label} (Press ${tab.shortcut})`}
                  onClick={() => setActiveTab(tab.id)}
                  className={`relative z-10 flex items-center gap-2 px-3 py-1.5 rounded-xl text-xs font-medium transition-colors duration-200 cursor-pointer shrink-0 select-none group focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none ${
                    isActive
                      ? 'text-foreground font-semibold'
                      : 'text-muted-foreground hover:text-foreground'
                  }`}
                  title={`${tab.label} (Quick Access: Press ${tab.shortcut})`}
                >
                  <span
                    aria-hidden="true"
                    className={`transition-transform duration-200 ${
                      isActive ? 'scale-110 text-primary' : 'group-hover:scale-105'
                    }`}
                  >
                    {tab.icon}
                  </span>
                  <span>{tab.label}</span>
                  {tab.badge}
                  <span aria-hidden="true" className="hidden xl:inline-flex items-center justify-center px-1 py-0.2 text-[9px] font-mono rounded bg-muted/70 text-muted-foreground/80 border border-border/40 ml-0.5 opacity-60 group-hover:opacity-100 transition-opacity">
                    {tab.shortcut}
                  </span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Right Action Items */}
        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0 min-w-0">
          {/* PWA Install Button */}
          {installPrompt && (
            <Button
              variant="outline"
              size="sm"
              onClick={handleInstallApp}
              aria-label="Install TG Power Suite as local app"
              className="hidden sm:flex h-7 px-2 text-xs gap-1.5 border-primary/40 text-primary hover:bg-primary/10 cursor-pointer"
            >
              <Download className="w-3.5 h-3.5" />
              <span>Install App</span>
            </Button>
          )}

          <Button
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label={`Current theme: ${
              theme === 'cyber-emerald'
                ? 'Midnight Emerald'
                : theme === 'crimson-neon'
                ? 'Crimson Neon'
                : theme === 'dark'
                ? 'Onyx Dark'
                : 'Daylight'
            }. Click to switch theme`}
            className={`w-8 h-8 rounded-lg border transition-all cursor-pointer ${
              theme === 'cyber-emerald'
                ? 'border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20 shadow-sm shadow-emerald-500/10'
                : theme === 'crimson-neon'
                ? 'border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 shadow-sm shadow-rose-500/10'
                : 'border-border/50 hover:bg-accent'
            }`}
            title={`Current: ${
              theme === 'cyber-emerald'
                ? 'Midnight Emerald (Cyber Core)'
                : theme === 'crimson-neon'
                ? 'Crimson Neon (Red Core)'
                : theme === 'dark'
                ? 'Onyx Dark'
                : 'Daylight'
            } — Click to switch`}
          >
            {theme === 'cyber-emerald' ? (
              <Sparkles className="w-3.5 h-3.5 text-emerald-400 animate-pulse" />
            ) : theme === 'crimson-neon' ? (
              <Flame className="w-3.5 h-3.5 text-rose-500 animate-pulse" />
            ) : theme === 'dark' ? (
              <Moon className="w-3.5 h-3.5 text-sky-400" />
            ) : (
              <Sun className="w-3.5 h-3.5 text-amber-500" />
            )}
          </Button>

          {/* v3 Identity Account Pill (hidden in local loopback no-auth mode unless user signed in) */}
          {v3User ? (
            <div className="flex items-center gap-1.5 pl-2.5 py-1 pr-1 rounded-xl border border-border/60 bg-muted/40 text-xs shadow-xs">
              <User className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
              <span className="font-semibold text-foreground max-w-[100px] truncate" title={`Signed in as ${v3User.username}`}>
                {v3User.username}
              </span>
              {v3User.role === 'admin' && (
                <span className="text-[9px] uppercase px-1.5 py-0.5 rounded bg-primary/15 text-primary font-mono font-bold tracking-wider">
                  Admin
                </span>
              )}
              <button
                onClick={async () => {
                  try {
                    await api.v3Logout();
                  } finally {
                    await refreshV3User();
                  }
                }}
                title="Sign Out"
                aria-label="Sign Out"
                className="p-1 rounded-lg hover:bg-destructive/15 text-muted-foreground hover:text-destructive transition-colors ml-0.5 cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : !isLocalNoAuth ? (
            <button
              onClick={() => setMultiTenantModalOpen(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-primary/40 text-primary hover:bg-primary/10 text-xs font-medium transition-all cursor-pointer shadow-xs"
            >
              <User className="w-3.5 h-3.5" />
              <span>Sign In</span>
            </button>
          ) : null}

          {/* Telegram MTProto Auth Status Button (Visible when logged into v3 or local loopback mode) */}
          {(v3User || isLocalNoAuth) && (
            <button
              onClick={() => {
                if (v3User && !v3User.is_admin && !isLocalNoAuth) {
                  setActiveTab('settings');
                } else {
                  setAuthModalOpen(true);
                }
              }}
              aria-label={
                v3User && !v3User.is_admin && !isLocalNoAuth
                  ? 'Manage linked Telegram accounts in Settings'
                  : authStatus?.authenticated
                    ? `Telegram account connected as ${authStatus.first_name || authStatus.username || 'user'}. Click to manage session`
                    : 'Connect Telegram account via QR or phone'
              }
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl border text-xs font-medium transition-all duration-200 cursor-pointer focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none ${
                authStatus?.authenticated || v3User
                  ? 'bg-emerald-500/10 border-emerald-500/35 text-emerald-700 dark:text-emerald-400 hover:bg-emerald-500/20 shadow-xs'
                  : 'bg-primary text-primary-foreground hover:opacity-90 shadow-sm'
              }`}
            >
              <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate max-w-[130px]">
                {v3User && !v3User.is_admin && !isLocalNoAuth
                  ? 'Linked Accounts'
                  : authStatus?.authenticated
                    ? authStatus.first_name || authStatus.username || 'Authorized'
                    : 'Connect Telegram'}
              </span>
            </button>
          )}
        </div>
      </div>

      {/* Mobile Nav Bar */}
      <nav
        role="tablist"
        aria-label="Mobile Navigation"
        className="md:hidden flex items-center justify-around border-t border-border/40 px-2 py-1.5 bg-card/85 backdrop-blur-md"
      >
        {tabs.map((tab) => {
          const isActive = normalizedTab === tab.id;
          return (
            <button
              key={tab.id}
              role="tab"
              aria-selected={isActive}
              aria-label={`${tab.label} tab`}
              onClick={() => setActiveTab(tab.id)}
              className={`relative flex flex-col items-center gap-0.5 px-3 py-1 rounded-xl text-[10px] font-medium transition-all duration-200 cursor-pointer ${
                isActive
                  ? 'bg-background text-foreground font-bold shadow-xs border border-border/70'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <div className="relative">
                <span className={isActive ? 'text-primary' : ''}>{tab.icon}</span>
                {tab.badge && <span className="absolute -top-1 -right-1">{tab.badge}</span>}
              </div>
              <span>{tab.label.split(' ')[0]}</span>
            </button>
          );
        })}
      </nav>
    </header>
  );
};
