import React, { useEffect, useState } from 'react';
import { useApp } from '@/context/AppContext';
import { api, ApiRequestError, toContextualError } from '@/services/api';
import { ErrorStateBanner, type ContextualErrorInfo } from '@/components/ErrorStateBanner';
import { readStorage, writeStorage } from '@/lib/clipboard';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Slider } from '@/components/ui/slider';
import { Switch } from '@/components/ui/switch';
import {
  Flame,
  FolderDown,
  HardDrive,
  Languages,
  Moon,
  RotateCcw,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  Trash2,
  Tv,
  Wifi,
  Zap,
} from 'lucide-react';
import { SecondaryAuthModal } from '@/components/SecondaryAuthModal';
import type { SecondaryAuthStatus } from '@/types';

export const SettingsView: React.FC = () => {
  const { authStatus, setAuthModalOpen, refreshAuth, theme, setTheme, addToast } = useApp();
  const showLegacyGlobalCards = true;
  const [lanPairCode, setLanPairCode] = useState<string | null>(null);
  const [lanPairLoading, setLanPairLoading] = useState(false);
  const [lanDevices, setLanDevices] = useState<
    Array<{ device_id: string; label: string; ip: string; created_at: number; expires_at: number; revoked: boolean }>
  >([]);

  useEffect(() => {
    api.listLanDevices().then((r) => setLanDevices(r.devices || [])).catch(() => {});
  }, [lanPairCode]);
  const [preferredPlayer, setPreferredPlayer] = useState<'vlc' | 'web'>(() => {
    const val = readStorage('tg_player_pref', 'vlc');
    return val === 'web' ? 'web' : 'vlc';
  });
  const [bufferSizeMb, setBufferSizeMb] = useState<number>(() => {
    return Number(readStorage('tg_buffer_mb', '4') || 4);
  });
  const [networkCachingMs, setNetworkCachingMs] = useState<number>(() => {
    return Number(readStorage('tg_network_caching', '1000') || 1000);
  });
  const [subLanguage, setSubLanguage] = useState<string>(() => {
    return readStorage('tg_sub_lang', 'eng,tam,hin,all');
  });
  const [audioLanguage, setAudioLanguage] = useState<string>(() => {
    return readStorage('tg_audio_lang', 'tam,eng,hin,tel,mal,kan,all');
  });
  const [cacheStatus, setCacheStatus] = useState<{ total_mb?: number; size_mb?: number; file_count?: number } | null>(null);
  const [networkInfo, setNetworkInfo] = useState<{ local_ip?: string; primary_ip?: string; lan_ip?: string; port?: number; latency_ms?: number } | null>(null);
  const [offlineSaver, setOfflineSaver] = useState<boolean>(false);
  const [togglingOffline, setTogglingOffline] = useState<boolean>(false);
  const [togglingTurbo, setTogglingTurbo] = useState<boolean>(false);
  const [secondaryStatus, setSecondaryStatus] = useState<SecondaryAuthStatus | null>(null);
  const [secondaryModalOpen, setSecondaryModalOpen] = useState(false);
  const [secondaryModalMode, setSecondaryModalMode] = useState<'manage' | 'add'>('manage');
  const [clearingCache, setClearingCache] = useState(false);
  const [showClearCacheConfirm, setShowClearCacheConfirm] = useState(false);
  const [showResetSettingsConfirm, setShowResetSettingsConfirm] = useState(false);
  const [pinging, setPinging] = useState(false);
  const [pingResult, setPingResult] = useState<number | null>(null);
  const [settingsError, setSettingsError] = useState<ContextualErrorInfo | null>(null);

  const loadCacheStatus = async () => {
    try {
      const res = await api.getMediaCacheStatus();
      setCacheStatus(res);
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
        setSettingsError(toContextualError(err, 'Media Cache Status', 'Unable to fetch disk cache status.'));
      }
    }
  };

  const loadNetworkInfo = async () => {
    try {
      const res = await api.getSystemNetwork();
      setNetworkInfo(res);
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
        setSettingsError(toContextualError(err, 'Network & LAN Status', 'Unable to fetch backend network status.'));
      }
    }
  };

  const loadOfflineSaver = async () => {
    try {
      const res = await api.getOfflineSaverStatus();
      setOfflineSaver(Boolean(res?.enabled));
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
        setSettingsError(toContextualError(err, 'Offline Cinema Setting', 'Unable to query Offline Saver status.'));
      }
    }
  };

  const loadSecondaryAuth = async () => {
    try {
      const res = await api.getSecondaryAuthStatus();
      setSecondaryStatus(res);
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
        setSettingsError(toContextualError(err, 'Multi-Account Turbo Status', 'Unable to query Multi-Account Turbo status.'));
      }
    }
  };

  const handleTurboAuthSuccess = async () => {
    await Promise.all([loadSecondaryAuth(), refreshAuth()]);
  };

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadCacheStatus();
      void loadNetworkInfo();
      void loadOfflineSaver();
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (!showLegacyGlobalCards) return;
    const timer = setTimeout(() => {
      void loadSecondaryAuth();
    }, 0);
    return () => clearTimeout(timer);
  }, [authStatus?.authenticated, showLegacyGlobalCards]);

  const handleToggleOfflineSaver = async (enabled: boolean) => {
    if (togglingOffline) return;
    const prev = offlineSaver;
    setTogglingOffline(true);
    setOfflineSaver(enabled);
    try {
      await api.toggleOfflineSaver(enabled);
      addToast({
        type: 'success',
        title: 'Offline Cinema Organizer',
        message: enabled
          ? 'Completed streams will automatically save to ~/Videos/Telegram_Cinema'
          : 'Offline stream saving disabled.',
      });
    } catch (err: any) {
      setOfflineSaver(prev);
      addToast({ type: 'error', title: 'Error', message: err.message });
    } finally {
      setTogglingOffline(false);
    }
  };

  const handleToggleTurbo = async (enabled: boolean) => {
    if (togglingTurbo) return;
    setTogglingTurbo(true);
    try {
      await api.toggleSecondaryTurbo(enabled);
      setSecondaryStatus((prev) => (prev ? { ...prev, enabled } : { enabled, authenticated: false }));
      addToast({
        type: 'success',
        title: enabled ? 'Turbo Pooling Enabled' : 'Turbo Pooling Disabled',
        message: enabled
          ? 'Multi-Account MTProto pooling will accelerate all streams and downloads (2x).'
          : 'Using single Telegram account for transfers.',
      });
    } catch (err: any) {
      addToast({ type: 'error', title: 'Error', message: err.message });
    } finally {
      setTogglingTurbo(false);
    }
  };

  const handlePlayerChange = (player: 'vlc' | 'web') => {
    setPreferredPlayer(player);
    writeStorage('tg_player_pref', player);
    addToast({
      type: 'info',
      title: 'Player Saved',
      message: `Default media player set to ${player === 'web' ? 'Browser Preview' : 'VLC'}.`,
    });
  };

  const handleBufferChange = (val: number[]) => {
    const size = val[0] || 4;
    setBufferSizeMb(size);
    writeStorage('tg_buffer_mb', String(size));
  };

  const handleNetworkCachingChange = (val: number[]) => {
    const ms = val[0] || 300;
    setNetworkCachingMs(ms);
    writeStorage('tg_network_caching', String(ms));
  };

  const handleSubLanguageChange = (lang: string) => {
    setSubLanguage(lang);
    writeStorage('tg_sub_lang', lang);
    addToast({ type: 'info', title: 'Preferences', message: 'Subtitle language preferences saved.' });
  };

  const handleAudioLanguageChange = (lang: string) => {
    setAudioLanguage(lang);
    writeStorage('tg_audio_lang', lang);
    addToast({ type: 'info', title: 'Preferences', message: 'Audio language preferences saved.' });
  };

  const handleClearCache = async () => {
    setClearingCache(true);
    try {
      await api.clearMediaCache();
      addToast({
        type: 'success',
        title: 'Cache Cleared',
        message: 'All temporary video preview chunks and metadata cleared.',
      });
      loadCacheStatus();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Error', message: err.message });
    } finally {
      setClearingCache(false);
    }
  };

  const handleResetSettings = () => {
    setShowResetSettingsConfirm(false);
    setPreferredPlayer('vlc');
    writeStorage('tg_player_pref', 'vlc');
    setBufferSizeMb(4);
    writeStorage('tg_buffer_mb', '4');
    setNetworkCachingMs(1000);
    writeStorage('tg_network_caching', '1000');
    setSubLanguage('eng,tam,hin,all');
    writeStorage('tg_sub_lang', 'eng,tam,hin,all');
    setAudioLanguage('tam,eng,hin,tel,mal,kan,all');
    writeStorage('tg_audio_lang', 'tam,eng,hin,tel,mal,kan,all');
    setTheme('cyber-emerald');
    addToast({
      type: 'success',
      title: 'Settings Reset',
      message: 'All client preferences have been restored to default values.',
    });
  };

  const handleTestPing = async () => {
    if (pinging) return;
    setPinging(true);
    const start = performance.now();
    try {
      await api.getAuthStatus();
      const elapsed = Math.round(performance.now() - start);
      setPingResult(elapsed);
      addToast({
        type: 'success',
        title: 'Latency Test',
        message: `Round-trip response: ${elapsed}ms`,
      });
    } catch (err: any) {
      setPingResult(null);
      addToast({
        type: 'error',
        title: 'Latency Test Failed',
        message: err?.message || 'Unable to reach backend endpoint.',
      });
    } finally {
      setPinging(false);
    }
  };

  return (
    <div className="w-full max-w-[1920px] mx-auto px-4 sm:px-6 lg:px-8 py-5 space-y-5 animate-in fade-in duration-300">
      {/* Header */}
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0 shadow-inner">
          <Settings className="w-5 h-5" />
        </div>
        <div>
          <h1 className="text-base font-semibold text-foreground">Application Preferences & Hardware</h1>
          <p className="text-xs text-muted-foreground mt-0.5">
            Manage your MTProto Telegram session, playback buffers, language tracks, and local storage.
          </p>
        </div>
      </div>

      {settingsError && (
        <ErrorStateBanner
          error={settingsError}
          onRetry={() => {
            setSettingsError(null);
            void Promise.all([loadCacheStatus(), loadNetworkInfo(), loadOfflineSaver(), loadSecondaryAuth()]);
          }}
        />
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-4 items-stretch">
        {/* Theme & Display Mode Card */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
              <h2 className="text-sm font-semibold text-foreground">Theme & Interface Style</h2>
            </div>
            <Badge
              variant="outline"
              className={
                theme === 'cyber-emerald'
                  ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-400 bg-emerald-500/15 text-[10px]'
                  : theme === 'crimson-neon'
                  ? 'border-rose-500/40 text-rose-700 dark:text-rose-400 bg-rose-500/15 text-[10px]'
                  : 'text-[10px]'
              }
            >
              {theme === 'cyber-emerald'
                ? 'Cyber Core'
                : theme === 'crimson-neon'
                ? 'Crimson Neon'
                : theme === 'dark'
                ? 'Onyx Dark'
                : 'Daylight'}
            </Badge>
          </div>

          <div className="grid grid-cols-2 gap-2.5 pt-1">
            <button
              onClick={() => setTheme('cyber-emerald')}
              className={`p-3 rounded-xl border text-left flex flex-col justify-between gap-2 transition-all cursor-pointer ${
                theme === 'cyber-emerald'
                  ? 'border-emerald-500/50 bg-emerald-500/10 ring-1 ring-emerald-500/40 shadow-sm'
                  : 'border-border/70 bg-card/40 hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="w-3.5 h-3.5 rounded-full bg-emerald-500 shadow-sm shadow-emerald-500/50" />
                <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
              </div>
              <div>
                <div className="text-xs font-semibold text-foreground">Midnight Emerald</div>
                <div className="text-[10px] text-muted-foreground">Cyber Core Glow</div>
              </div>
            </button>

            <button
              onClick={() => setTheme('crimson-neon')}
              className={`p-3 rounded-xl border text-left flex flex-col justify-between gap-2 transition-all cursor-pointer ${
                theme === 'crimson-neon'
                  ? 'border-rose-500/50 bg-rose-500/10 ring-1 ring-rose-500/40 shadow-sm'
                  : 'border-border/70 bg-card/40 hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="w-3.5 h-3.5 rounded-full bg-rose-500 shadow-sm shadow-rose-500/50" />
                <Flame className="w-3.5 h-3.5 text-rose-400" />
              </div>
              <div>
                <div className="text-xs font-semibold text-foreground">Crimson Neon</div>
                <div className="text-[10px] text-muted-foreground">Cyber Scarlet Glow</div>
              </div>
            </button>

            <button
              onClick={() => setTheme('dark')}
              className={`p-3 rounded-xl border text-left flex flex-col justify-between gap-2 transition-all cursor-pointer ${
                theme === 'dark'
                  ? 'border-sky-500/50 bg-sky-500/10 ring-1 ring-sky-500/40 shadow-sm'
                  : 'border-border/70 bg-card/40 hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="w-3.5 h-3.5 rounded-full bg-slate-400" />
                <Moon className="w-3.5 h-3.5 text-sky-400" />
              </div>
              <div>
                <div className="text-xs font-semibold text-foreground">Onyx Dark</div>
                <div className="text-[10px] text-muted-foreground">Monochrome Slate</div>
              </div>
            </button>

            <button
              onClick={() => setTheme('light')}
              className={`p-3 rounded-xl border text-left flex flex-col justify-between gap-2 transition-all cursor-pointer ${
                theme === 'light'
                  ? 'border-amber-500/50 bg-amber-500/10 ring-1 ring-amber-500/40 shadow-sm'
                  : 'border-border/70 bg-card/40 hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="w-3.5 h-3.5 rounded-full bg-amber-400" />
                <Sun className="w-3.5 h-3.5 text-amber-500" />
              </div>
              <div>
                <div className="text-xs font-semibold text-foreground">Daylight</div>
                <div className="text-[10px] text-muted-foreground">Clean Crisp Light</div>
              </div>
            </button>
          </div>
        </div>

        {showLegacyGlobalCards && (
          <>
        {/* Telegram Account Card */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <ShieldCheck className="w-4 h-4 text-primary shrink-0" />
              <h2 className="text-sm font-semibold text-foreground truncate">Telegram MTProto Session</h2>
            </div>
            <Badge
              variant="outline"
              className={
                authStatus?.authenticated
                  ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 text-[10px] shrink-0'
                  : 'bg-muted text-muted-foreground text-[10px] shrink-0'
              }
            >
              {authStatus?.authenticated ? 'Authorized' : 'Disconnected'}
            </Badge>
          </div>

          {authStatus?.authenticated ? (
            <div className="space-y-3 pt-1">
              <div className="p-3.5 rounded-xl bg-accent/40 border border-border flex items-center gap-3">
                <div className="w-11 h-11 rounded-full bg-primary/20 flex items-center justify-center font-bold text-primary text-base shrink-0">
                  {(authStatus.first_name && authStatus.first_name !== '.' ? authStatus.first_name : authStatus.username || 'U').charAt(0).toUpperCase()}
                </div>
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-foreground truncate">
                    {(authStatus.first_name && authStatus.first_name.trim() !== '.' ? authStatus.first_name : null) ||
                      (authStatus.username ? `@${authStatus.username}` : authStatus.phone || 'Telegram User')}
                  </div>
                  {authStatus.username && (
                    <div className="text-[11px] text-muted-foreground">@{authStatus.username}</div>
                  )}
                  {authStatus.phone && (
                    <div className="text-[11px] text-muted-foreground font-mono">{authStatus.phone}</div>
                  )}
                </div>
              </div>

              <Button
                variant="outline"
                size="sm"
                onClick={() => setAuthModalOpen(true)}
                className="w-full text-xs cursor-pointer"
              >
                Manage Telegram Session
              </Button>
            </div>
          ) : (
            <div className="space-y-3 pt-1">
              <p className="text-xs text-muted-foreground">
                No active Telegram MTProto session. Sign in to access your saved files and channels.
              </p>
              <Button
                variant="default"
                size="sm"
                onClick={() => setAuthModalOpen(true)}
                className="w-full text-xs cursor-pointer"
              >
                Connect Telegram MTProto
              </Button>
            </div>
          )}
        </div>

        {/* Multi-Account Turbo Card */}
        {(() => {
          const turboAccounts =
            secondaryStatus?.accounts && secondaryStatus.accounts.length > 0
              ? secondaryStatus.accounts
              : secondaryStatus?.authenticated && secondaryStatus.user
              ? [{ ...secondaryStatus.user, slot: secondaryStatus.user.slot ?? 2 }]
              : [];
          const maxExtra = secondaryStatus?.max_extra_accounts ?? 2;
          const primaryAuthed = secondaryStatus?.primary_authenticated ?? authStatus?.authenticated;
          const canAddAnother = !primaryAuthed || turboAccounts.length < maxExtra;
          const poolMultiplier = secondaryStatus?.total_logged_in ?? turboAccounts.length + (primaryAuthed ? 1 : 0);
          const turboEnabled = secondaryStatus?.enabled ?? true;

          return (
            <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <div className="p-1.5 rounded-lg bg-amber-500/10 text-amber-600 dark:text-amber-400 shrink-0">
                    <Zap className="w-4 h-4 fill-amber-500/20" />
                  </div>
                  <div className="min-w-0">
                    <h2 className="text-sm font-semibold text-foreground">
                      Multi-Account Turbo
                    </h2>
                    <span className="text-[11px] text-muted-foreground leading-snug block">
                      {Math.max(2, poolMultiplier)}x Aggregate MTProto Pool
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <Badge
                    variant="outline"
                    className={
                      turboEnabled
                        ? 'bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30 text-[10px]'
                        : 'bg-muted text-muted-foreground text-[10px]'
                    }
                  >
                    {turboAccounts.length > 0 && turboEnabled
                      ? `⚡ ${Math.max(2, poolMultiplier)}x Active`
                      : turboEnabled
                      ? '⚡ ON (Default)'
                      : 'Paused'}
                  </Badge>
                  <Switch
                    aria-label="Toggle Multi-Account Turbo Pooling"
                    checked={turboEnabled}
                    disabled={togglingTurbo}
                    onCheckedChange={handleToggleTurbo}
                    className="scale-90 cursor-pointer"
                  />
                </div>
              </div>

              <p className="text-xs text-muted-foreground leading-relaxed">
                Distribute media chunk downloads across distinct Telegram MTProto sessions to avoid single-connection bandwidth throttling.
              </p>

              {turboAccounts.length > 0 ? (
                <div className="space-y-2.5 pt-1 flex-1 flex flex-col justify-between">
                  <div className="space-y-2 max-h-48 overflow-y-auto pr-0.5 scrollbar-thin">
                    {turboAccounts.map((acc) => {
                      const cleanName =
                        (acc.name && acc.name.trim() !== '.' ? acc.name.trim() : null) ||
                        (acc.first_name && acc.first_name.trim() !== '.' ? acc.first_name.trim() : null) ||
                        (acc.username ? `@${acc.username}` : null) ||
                        acc.phone ||
                        `Account #${acc.slot}`;
                      const showUsername = Boolean(acc.username && cleanName !== `@${acc.username}`);
                      const showPhone = Boolean(acc.phone && cleanName !== acc.phone);
                      return (
                        <div key={acc.slot} className="p-3 rounded-xl bg-accent/40 border border-border flex items-center gap-3">
                          <div className="w-9 h-9 rounded-full bg-amber-500/20 flex items-center justify-center font-bold text-amber-600 dark:text-amber-400 text-sm shrink-0">
                            {cleanName.replace(/^@/, '').charAt(0).toUpperCase() || acc.slot}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="text-xs font-semibold text-foreground truncate">
                                {cleanName}
                              </span>
                              <Badge variant="outline" className="text-[9px] bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30 py-0 px-1">
                                #{acc.slot}
                              </Badge>
                              {acc.is_premium && (
                                <Badge variant="outline" className="text-[9px] bg-primary/10 text-primary border-primary/20 py-0 px-1">
                                  Premium
                                </Badge>
                              )}
                            </div>
                            {(showUsername || showPhone) && (
                              <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
                                {showUsername && <span>@{acc.username}</span>}
                                {showPhone && <span className="font-mono">{acc.phone}</span>}
                              </div>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  <div className="flex items-center gap-2 pt-1">
                    {canAddAnother && (
                      <Button
                        variant="default"
                        size="sm"
                        onClick={() => {
                          setSecondaryModalMode('add');
                          setSecondaryModalOpen(true);
                        }}
                        className="flex-1 text-xs cursor-pointer bg-amber-600 hover:bg-amber-700 text-white border-0 shadow-sm"
                      >
                        <Zap className="w-3.5 h-3.5 mr-1 fill-white" />
                        Add Another Account
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setSecondaryModalMode('manage');
                        setSecondaryModalOpen(true);
                      }}
                      className={`${canAddAnother ? '' : 'w-full'} text-xs cursor-pointer`}
                    >
                      Manage ({turboAccounts.length})
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="space-y-3 pt-1">
                  <div className="text-xs text-muted-foreground bg-accent/30 p-3 rounded-lg border border-border leading-relaxed">
                    ⚡ Connect distinct Telegram accounts to pool chunk downloads across multiple MTProto sessions. Duplicate logins are automatically blocked.
                  </div>
                  <Button
                    variant="default"
                    size="sm"
                    onClick={() => {
                      setSecondaryModalMode('add');
                      setSecondaryModalOpen(true);
                    }}
                    className="w-full text-xs cursor-pointer bg-amber-600 hover:bg-amber-700 text-white border-0 shadow-sm"
                  >
                    <Zap className="w-3.5 h-3.5 mr-1.5 fill-white" />
                    Add Another Account (Throughput Pooling)
                  </Button>
                </div>
              )}
            </div>
          );
        })()}
          </>
        )}

        {/* Media Player Engine & Buffering */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center gap-2">
            <Tv className="w-4 h-4 text-primary" />
            <h2 className="text-sm font-semibold text-foreground">Media Player Engine</h2>
          </div>

          <div className="space-y-3.5 pt-1">
            <div className="space-y-1.5">
              <span id="default-playback-launcher-label" className="block text-xs text-muted-foreground">
                Default Playback Launcher
              </span>
              <div
                role="radiogroup"
                aria-labelledby="default-playback-launcher-label"
                className="grid grid-cols-2 gap-2"
              >
                {(
                  [
                    { id: 'vlc', label: 'VLC Media' },
                    { id: 'web', label: 'Browser Preview' },
                  ] as const
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    role="radio"
                    aria-checked={preferredPlayer === p.id}
                    onClick={() => handlePlayerChange(p.id)}
                    className={`p-2 rounded-xl border text-xs font-medium text-center transition-all cursor-pointer ${
                      preferredPlayer === p.id
                        ? 'border-primary bg-primary/10 text-primary font-semibold shadow-sm'
                        : 'border-border bg-accent/20 text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Fast-Seek Buffer Slider */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">Fast-Seek Pre-fetch Buffer</span>
                <span className="font-mono font-semibold text-foreground">{bufferSizeMb} MB</span>
              </div>
              <Slider
                aria-label="Stream buffer size in megabytes"
                value={[bufferSizeMb]}
                min={1}
                max={16}
                step={1}
                onValueChange={handleBufferChange}
                className="cursor-pointer"
              />
            </div>

            {/* VLC Network Caching Slider */}
            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">VLC Network Caching</span>
                <span className="font-mono font-semibold text-foreground">{networkCachingMs} ms</span>
              </div>
              <Slider
                aria-label="Network caching latency in milliseconds"
                value={[networkCachingMs]}
                min={100}
                max={2000}
                step={50}
                onValueChange={handleNetworkCachingChange}
                className="cursor-pointer"
              />
            </div>
          </div>
        </div>

        {/* Audio & Subtitle Language Preferences */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center gap-2">
            <Languages className="w-4 h-4 text-primary" />
            <h2 className="text-sm font-semibold text-foreground">Audio & Subtitle Tracks</h2>
          </div>

          <div className="space-y-3.5 pt-1">
            <div className="space-y-1.5">
              <label htmlFor="settings-sub-lang" className="text-xs text-muted-foreground">Preferred Subtitle Language</label>
              <select
                id="settings-sub-lang"
                value={subLanguage}
                onChange={(e) => handleSubLanguageChange(e.target.value)}
                className="w-full h-9 rounded-lg border border-input bg-background text-foreground px-3 text-xs focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer font-medium"
              >
                <option value="eng,tam,hin,all" className="bg-card text-foreground">English + Regional (Default)</option>
                <option value="eng" className="bg-card text-foreground">English Only</option>
                <option value="tam" className="bg-card text-foreground">Tamil</option>
                <option value="hin" className="bg-card text-foreground">Hindi</option>
                <option value="all" className="bg-card text-foreground">Auto All Tracks</option>
                <option value="none" className="bg-card text-foreground">Disabled</option>
              </select>
            </div>

            <div className="space-y-1.5">
              <label htmlFor="settings-audio-lang" className="text-xs text-muted-foreground">Preferred Audio Language</label>
              <select
                id="settings-audio-lang"
                value={audioLanguage}
                onChange={(e) => handleAudioLanguageChange(e.target.value)}
                className="w-full h-9 rounded-lg border border-input bg-background text-foreground px-3 text-xs focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer font-medium"
              >
                <option value="tam,eng,hin,tel,mal,kan,all" className="bg-card text-foreground">Regional + English (Default)</option>
                <option value="eng" className="bg-card text-foreground">English</option>
                <option value="tam" className="bg-card text-foreground">Tamil</option>
                <option value="hin" className="bg-card text-foreground">Hindi</option>
                <option value="tel" className="bg-card text-foreground">Telugu</option>
                <option value="mal" className="bg-card text-foreground">Malayalam</option>
                <option value="all" className="bg-card text-foreground">Original Track</option>
              </select>
            </div>
          </div>
        </div>

        {/* Storage, Cache & Network Diagnostics */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <HardDrive className="w-4 h-4 text-primary" />
              <h2 className="text-sm font-semibold text-foreground">Storage & Diagnostics</h2>
            </div>
            {cacheStatus && (
              <Badge variant="secondary" className="text-[10px] font-mono">
                {((cacheStatus as any).total_mb ?? (cacheStatus as any).size_mb ?? 0).toFixed(1)} MB
              </Badge>
            )}
          </div>

          <div className="space-y-2 text-xs font-mono">
            <div className="flex items-center justify-between p-2 rounded-lg bg-accent/30">
              <span className="text-muted-foreground">Server Endpoint:</span>
              <span className="text-foreground">{networkInfo?.primary_ip || networkInfo?.lan_ip || networkInfo?.local_ip || '127.0.0.1'}:{networkInfo?.port || 8088}</span>
            </div>
            <div className="flex items-center justify-between p-2 rounded-lg bg-accent/30">
              <span className="text-muted-foreground">Round-Trip Latency:</span>
              <span className="text-emerald-600 dark:text-emerald-400 font-semibold">
                {pingResult !== null ? `${pingResult} ms` : pinging ? 'Measuring...' : 'Ready'}
              </span>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2 pt-1">
            <Button
              variant="outline"
              size="sm"
              onClick={handleTestPing}
              disabled={pinging}
              className="h-8 text-xs gap-1.5 cursor-pointer"
            >
              <Wifi className={`w-3.5 h-3.5 ${pinging ? 'animate-pulse' : ''}`} />
              <span>{pinging ? 'Testing...' : 'Test Latency'}</span>
            </Button>
            {!showClearCacheConfirm ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setShowClearCacheConfirm(true)}
                disabled={clearingCache}
                className="h-8 text-xs gap-1.5 cursor-pointer text-destructive hover:bg-destructive/10 border-destructive/30"
              >
                <Trash2 className="w-3.5 h-3.5 text-destructive" />
                <span>{clearingCache ? 'Clearing...' : 'Flush Cache'}</span>
              </Button>
            ) : (
              <div className="flex items-center gap-1.5 col-span-2">
                <Button
                  variant="destructive"
                  size="sm"
                  onClick={async () => {
                    setShowClearCacheConfirm(false);
                    await handleClearCache();
                  }}
                  disabled={clearingCache}
                  className="h-8 text-[11px] flex-1 cursor-pointer"
                >
                  Confirm Flush
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setShowClearCacheConfirm(false)}
                  disabled={clearingCache}
                  className="h-8 text-[11px] cursor-pointer"
                >
                  Cancel
                </Button>
              </div>
            )}
          </div>
        </div>

        {/* Offline Cinema Library Organizer Card */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <FolderDown className="w-4 h-4 text-primary" />
              <h2 className="text-sm font-semibold text-foreground">Offline Cinema Organizer</h2>
            </div>
            <Switch
              aria-label="Toggle Offline Cinema Organizer"
              checked={offlineSaver}
              disabled={togglingOffline}
              onCheckedChange={handleToggleOfflineSaver}
              className="cursor-pointer"
            />
          </div>

          <div className="space-y-2 text-xs">
            <p className="text-muted-foreground leading-relaxed">
              Automatically saves fully streamed videos into your organized offline library at{' '}
              <span className="font-mono text-foreground font-medium">~/Videos/Telegram_Cinema/</span>.
            </p>
            <div className="p-2.5 rounded-lg bg-accent/30 space-y-1 font-mono text-[11px] text-muted-foreground">
              <div className="text-foreground font-semibold">Automatic Structure:</div>
              <div>• Movies: <span className="text-emerald-700 dark:text-emerald-400">Movies/Title (Year)/Title.mp4</span></div>
              <div>• TV Series: <span className="text-emerald-700 dark:text-emerald-400">TV_Shows/Title/Season XX/Episode.mp4</span></div>
              <div>• Subtitles: <span className="text-emerald-700 dark:text-emerald-400">Auto-synced .srt tracks side-by-side</span></div>
            </div>
          </div>
        </div>

        {/* Reset All Settings to Defaults Card */}
        <div className="p-5 rounded-2xl border border-border/70 bg-card/85 backdrop-blur-md shadow-sm space-y-4 h-full flex flex-col">
          <div className="flex items-center gap-2">
            <RotateCcw className="w-4 h-4 text-destructive" />
            <h2 className="text-sm font-semibold text-foreground">Reset Application Settings</h2>
          </div>
          <p className="text-xs text-muted-foreground leading-relaxed">
            Restore all local playback preferences, stream buffers, language filters, and theme styling back to factory defaults. Your Telegram session and downloaded files will remain intact.
          </p>
          {!showResetSettingsConfirm ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setShowResetSettingsConfirm(true)}
              className="h-8 text-xs gap-1.5 cursor-pointer text-destructive hover:bg-destructive/10 border-destructive/30"
            >
              <RotateCcw className="w-3.5 h-3.5 text-destructive" />
              <span>Reset All Settings to Defaults</span>
            </Button>
          ) : (
            <div className="p-3 rounded-lg bg-destructive/10 border border-destructive/20 space-y-2.5">
              <p className="text-xs text-foreground font-medium">
                Are you sure you want to reset all preferences to default values?
              </p>
              <div className="flex items-center gap-2">
                <Button
                  variant="destructive"
                  size="sm"
                  onClick={handleResetSettings}
                  className="h-8 text-xs cursor-pointer"
                >
                  Confirm Reset
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowResetSettingsConfirm(false)}
                  className="h-8 text-xs cursor-pointer"
                >
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* LAN Device Pairing Card */}
      <div className="rounded-xl border border-border bg-card p-5 space-y-3 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-foreground">LAN Device Pairing</h3>
            <p className="text-xs text-muted-foreground">
              When LAN access is enabled, generate a one-time 6-digit code to pair a phone, tablet, or secondary browser without configuring tokens.
            </p>
          </div>
          <Button
            size="sm"
            variant="outline"
            disabled={lanPairLoading}
            onClick={async () => {
              setLanPairLoading(true);
              try {
                const res = await api.createLanPairCode();
                setLanPairCode(res.code);
                addToast({
                  type: 'success',
                  title: 'Pairing Code Ready',
                  message: `Code ${res.code} is valid for ${Math.round(res.expires_in / 60)} minutes.`,
                });
              } catch (err: any) {
                addToast({
                  type: 'error',
                  title: 'Pairing Code Unavailable',
                  message: err?.message || 'Pairing codes can only be generated from the local host.',
                });
              } finally {
                setLanPairLoading(false);
              }
            }}
            className="h-8 text-xs cursor-pointer"
          >
            {lanPairLoading ? 'Generating...' : 'Generate LAN Pairing Code'}
          </Button>
        </div>
        {lanPairCode && (
          <div className="flex items-center gap-3 p-3 rounded-lg bg-primary/10 border border-primary/20">
            <span className="text-xs text-muted-foreground">Active 6-Digit Code:</span>
            <code className="font-mono text-lg font-bold tracking-[0.35em] text-primary">{lanPairCode}</code>
            <span className="text-[11px] text-muted-foreground ml-auto">Expires in 5 min (one-time use)</span>
          </div>
        )}
        {lanDevices.filter((d) => !d.revoked).length > 0 && (
          <div className="space-y-1.5 pt-2 border-t border-border/60">
            <div className="text-[11px] font-medium text-muted-foreground">Paired LAN Devices</div>
            {lanDevices
              .filter((d) => !d.revoked)
              .map((dev) => (
                <div
                  key={dev.device_id}
                  className="flex items-center justify-between gap-2 text-xs px-3 py-2 rounded-lg bg-muted/40 border border-border/50"
                >
                  <div className="truncate">
                    <span className="font-medium text-foreground">{dev.label}</span>
                    <span className="text-muted-foreground ml-2 font-mono text-[11px]">{dev.device_id}</span>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 text-xs text-destructive hover:text-destructive cursor-pointer"
                    onClick={async () => {
                      await api.revokeLanDevice(dev.device_id);
                      setLanDevices((prev) => prev.map((d) => (d.device_id === dev.device_id ? { ...d, revoked: true } : d)));
                      addToast({ type: 'info', title: 'LAN Device Revoked', message: `Revoked access for ${dev.label}.` });
                    }}
                  >
                    Revoke
                  </Button>
                </div>
              ))}
          </div>
        )}
      </div>

      <SecondaryAuthModal
        open={secondaryModalOpen}
        onOpenChange={setSecondaryModalOpen}
        status={secondaryStatus}
        initialMode={secondaryModalMode}
        onSuccess={handleTurboAuthSuccess}
        addToast={addToast}
      />
    </div>
  );
};
