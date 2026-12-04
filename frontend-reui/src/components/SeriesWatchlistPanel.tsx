import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApp } from '@/context/AppContext';
import type {
  ChatItem,
  CinemaVideo,
  SeriesTrackerStatus,
  TrackedEpisodeRelease,
  TrackedSeriesRule,
} from '@/types';
import { api } from '@/services/api';
import { socketService } from '@/services/socket';
import { formatBytes } from '@/lib/formatters';
import { ChatPickerModal } from '@/components/ChatPickerModal';
import { VideoPlayerModal } from '@/components/VideoPlayerModal';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import {
  AlertCircle,
  Bell,
  Bookmark,
  Check,
  CheckCheck,
  ChevronDown,
  ChevronUp,
  Download,
  Pause,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  Tv,
  X,
} from 'lucide-react';

interface SeriesWatchlistPanelProps {
  compact?: boolean;
  onPlayVideo?: (video: CinemaVideo) => void;
}

const QUALITY_TARGET_OPTIONS = [
  { value: 0, label: 'Auto Best (4K > 1080p > 720p)' },
  { value: 2160, label: '4K / 2160p Target' },
  { value: 1080, label: '1080p Full HD Target' },
  { value: 720, label: '720p HD Target' },
];

const MIN_QUALITY_OPTIONS = [
  { value: 0, label: 'Any Quality' },
  { value: 720, label: '720p+' },
  { value: 1080, label: '1080p+' },
  { value: 2160, label: '4K Only' },
];

function formatCutoffBadge(season: number, episode: number): string {
  return `S${String(Math.max(0, season)).padStart(2, '0')}E${String(Math.max(0, episode)).padStart(2, '0')}`;
}

function formatNextPreview(seasonStr: string, epStr: string): string {
  const s = Math.max(0, Number(seasonStr) || 0);
  const e = Math.max(0, Number(epStr) || 0);
  if (s === 0 && e === 0) return 'Fetches all episodes from S01E01+';
  const nextS = Math.max(1, s);
  const nextEp = e + 1;
  return `Fetches S${String(nextS).padStart(2, '0')}E${String(nextEp).padStart(2, '0')}+ and S${String(nextS + 1).padStart(2, '0')}+`;
}

function formatTimeAgo(epochSec?: number): string {
  if (!epochSec) return '';
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - epochSec));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  return `${Math.floor(diff / 3600)}h ago`;
}

export const SeriesWatchlistPanel: React.FC<SeriesWatchlistPanelProps> = ({
  compact = false,
  onPlayVideo,
}) => {
  const { addToast } = useApp();
  const [rules, setRules] = useState<TrackedSeriesRule[]>([]);
  const [detections, setDetections] = useState<TrackedEpisodeRelease[]>([]);
  const [status, setStatus] = useState<SeriesTrackerStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [showCompactRules, setShowCompactRules] = useState(false);
  const [showAllCompactDetections, setShowAllCompactDetections] = useState(false);
  const [showWatchedHistory, setShowWatchedHistory] = useState(false);
  const [selectedRuleFilter, setSelectedRuleFilter] = useState<string | null>(null);
  const [isChannelPickerOpen, setChannelPickerOpen] = useState(false);
  const [previewVideo, setPreviewVideo] = useState<CinemaVideo | null>(null);
  const [busyActionId, setBusyActionId] = useState<string | null>(null);
  const [confirmDeleteRuleId, setConfirmDeleteRuleId] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Rule form state (used for both Add and Edit)
  const [title, setTitle] = useState('');
  const [aliasesInput, setAliasesInput] = useState('');
  const [lastSeason, setLastSeason] = useState('1');
  const [lastEpisode, setLastEpisode] = useState('0');
  const [preferredQuality, setPreferredQuality] = useState(0);
  const [minQuality, setMinQuality] = useState(0);
  const [qualityWaitSecs, setQualityWaitSecs] = useState(25);
  const [sourceChannels, setSourceChannels] = useState<string[]>([]);
  const [autoNotify, setAutoNotify] = useState(true);
  const [autoSaveMe, setAutoSaveMe] = useState(true);
  const [autoDownload, setAutoDownload] = useState(false);

  const resetForm = useCallback(() => {
    setEditingRuleId(null);
    setTitle('');
    setAliasesInput('');
    setLastSeason('1');
    setLastEpisode('0');
    setPreferredQuality(0);
    setMinQuality(0);
    setQualityWaitSecs(25);
    setSourceChannels([]);
    setAutoNotify(true);
    setAutoSaveMe(true);
    setAutoDownload(false);
  }, []);

  const startEditRule = useCallback((rule: TrackedSeriesRule) => {
    setEditingRuleId(rule.id);
    setTitle(rule.title);
    setAliasesInput((rule.aliases || []).join(', '));
    setLastSeason(String(rule.last_season ?? 0));
    setLastEpisode(String(rule.last_episode ?? 0));
    setPreferredQuality(rule.preferred_quality || 0);
    setMinQuality(rule.min_quality || 0);
    setQualityWaitSecs(rule.quality_wait_secs ?? 25);
    setSourceChannels(rule.source_channels || []);
    setAutoNotify(Boolean(rule.auto_notify));
    setAutoSaveMe(Boolean(rule.auto_save_me));
    setAutoDownload(Boolean(rule.auto_download));
    setShowAddForm(true);
  }, []);

  const loadState = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const state = await api.getSeriesTrackerState(120);
      if (!mountedRef.current) return;
      setRules(state.rules || []);
      setDetections(state.detections || []);
      setStatus(state.status || null);
    } catch (e: any) {
      if (!mountedRef.current) return;
      setLoadError(e?.message || 'Failed to load series tracker state.');
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, []);

  const scheduleLoadState = useCallback(() => {
    if (refreshTimerRef.current) {
      clearTimeout(refreshTimerRef.current);
    }
    refreshTimerRef.current = setTimeout(() => {
      refreshTimerRef.current = null;
      if (mountedRef.current) {
        void loadState();
      }
    }, 180);
  }, [loadState]);

  useEffect(() => {
    mountedRef.current = true;
    const timer = setTimeout(() => {
      if (mountedRef.current) {
        void loadState();
      }
    }, 0);
    const unsubEp = socketService.onSeriesEpisode(() => {
      scheduleLoadState();
    });
    const unsubUpd = socketService.onSeriesTrackerUpdate(() => {
      scheduleLoadState();
    });
    return () => {
      clearTimeout(timer);
      mountedRef.current = false;
      if (refreshTimerRef.current) {
        clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
      unsubEp();
      unsubUpd();
    };
  }, [loadState, scheduleLoadState]);

  const handleSaveRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) {
      addToast({ type: 'warning', title: 'Missing Title', message: 'Enter a series name such as "Heart Beat".' });
      return;
    }

    setScanning(true);
    try {
      const aliases = aliasesInput
        .split(',')
        .map((a) => a.trim())
        .filter(Boolean);
      const seasonNum = Math.max(0, Number(lastSeason) || 0);
      const epNum = Math.max(0, Number(lastEpisode) || 0);

      let savedRule: TrackedSeriesRule;
      let foundCount = 0;

      if (editingRuleId) {
        const res = await api.updateSeriesRule(editingRuleId, {
          title: title.trim(),
          aliases,
          last_season: seasonNum,
          last_episode: epNum,
          min_quality: minQuality,
          preferred_quality: preferredQuality,
          quality_wait_secs: qualityWaitSecs,
          source_channels: sourceChannels,
          auto_notify: autoNotify,
          auto_save_me: autoSaveMe,
          auto_download: autoDownload,
          scan_now: true,
        });
        savedRule = res.rule;
        foundCount = res.scan?.matched || 0;
      } else {
        const res = await api.upsertSeriesRule({
          title: title.trim(),
          aliases,
          last_season: seasonNum,
          last_episode: epNum,
          min_quality: minQuality,
          preferred_quality: preferredQuality,
          quality_wait_secs: qualityWaitSecs,
          source_channels: sourceChannels,
          auto_notify: autoNotify,
          auto_save_me: autoSaveMe,
          auto_download: autoDownload,
          enabled: true,
          scan_now: true,
        });
        savedRule = res.rule;
        foundCount = res.scan?.matched || 0;
      }

      addToast({
        type: 'success',
        title: `${editingRuleId ? 'Updated' : 'Tracking'} "${savedRule.title}"`,
        message:
          foundCount > 0
            ? `Found ${foundCount} matching episode(s) after ${formatCutoffBadge(savedRule.last_season, savedRule.last_episode)}.`
            : `Watching Telegram for episodes after ${formatCutoffBadge(savedRule.last_season, savedRule.last_episode)}.`,
      });
      resetForm();
      setShowAddForm(false);
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Failed to Save Show', message: err.message });
    } finally {
      setScanning(false);
    }
  };

  const handleScanNow = async (ruleId?: string) => {
    setScanning(true);
    try {
      const res = await api.scanSeriesNow(ruleId ? { rule_id: ruleId } : {});
      addToast({
        type: res.matched > 0 ? 'success' : 'info',
        title: 'Series Scan Complete',
        message:
          res.matched > 0
            ? `Fetched ${res.matched} episode(s) across ${res.scanned_chats} chat(s)${res.global_hits ? ` + ${res.global_hits} search hit(s)` : ''}.`
            : `Scanned ${res.scanned_chats} chat(s)${res.global_hits ? ` + ${res.global_hits} search hit(s)` : ''}. No newer episodes matched yet.`,
      });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Scan Failed', message: err.message });
    } finally {
      setScanning(false);
    }
  };

  const handleToggleRuleField = async (
    rule: TrackedSeriesRule,
    field: 'enabled' | 'auto_notify' | 'auto_save_me' | 'auto_download'
  ) => {
    const key = `rule_${rule.id}_${field}`;
    if (busyActionId) return;
    setBusyActionId(key);
    try {
      const nextVal = !rule[field];
      await api.updateSeriesRule(rule.id, {
        [field]: nextVal,
        scan_now: field === 'enabled' && nextVal,
      });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Update Failed', message: err.message });
    } finally {
      if (mountedRef.current) setBusyActionId(null);
    }
  };

  const handleDeleteRule = async (rule: TrackedSeriesRule) => {
    const key = `delete_${rule.id}`;
    if (busyActionId) return;
    setConfirmDeleteRuleId(null);
    setBusyActionId(key);
    try {
      await api.deleteSeriesRule(rule.id);
      if (editingRuleId === rule.id) {
        resetForm();
        setShowAddForm(false);
      }
      if (selectedRuleFilter === rule.id) {
        setSelectedRuleFilter(null);
      }
      addToast({ type: 'info', title: 'Stopped Tracking', message: `Removed "${rule.title}" from watchlist.` });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Delete Failed', message: err.message });
    } finally {
      if (mountedRef.current) setBusyActionId(null);
    }
  };

  const handleDetectionAction = async (det: TrackedEpisodeRelease, action: 'save_me' | 'download' | 'watched') => {
    setBusyActionId(`${det.id}_${action}`);
    try {
      await api.triggerSeriesDetectionAction(det.id, action);
      const messages = {
        save_me: `Saved ${det.series_title} ${det.episode_label} to Saved Messages.`,
        download: `Sent ${det.quality_label} release to download manager.`,
        watched: `Marked ${det.episode_label} watched and advanced cutoff.`,
      };
      addToast({ type: 'success', title: 'Action Complete', message: messages[action] });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Action Failed', message: err.message });
    } finally {
      setBusyActionId(null);
    }
  };

  const handleDismissDetection = async (det: TrackedEpisodeRelease) => {
    setBusyActionId(`${det.id}_dismiss`);
    try {
      await api.deleteSeriesDetection(det.id);
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Dismiss Failed', message: err.message });
    } finally {
      setBusyActionId(null);
    }
  };

  const handleMarkRuleWatched = async (ruleId: string, titleLabel: string) => {
    setBusyActionId(`mark_all_${ruleId}`);
    try {
      const res = await api.markSeriesRuleWatched(ruleId);
      addToast({
        type: 'success',
        title: `Updated "${titleLabel}"`,
        message: `Marked ${res.marked_count} episode(s) watched and advanced target cutoff.`,
      });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Update Failed', message: err.message });
    } finally {
      setBusyActionId(null);
    }
  };

  const handleClearWatched = async () => {
    setBusyActionId('clear_watched');
    try {
      const res = await api.clearWatchedSeriesDetections(selectedRuleFilter || undefined);
      addToast({ type: 'info', title: 'Cleared Watched', message: `Removed ${res.cleared} watched entry(s).` });
      await loadState();
    } catch (err: any) {
      addToast({ type: 'error', title: 'Clear Failed', message: err.message });
    } finally {
      setBusyActionId(null);
    }
  };

  const handleLaunchVlc = async (det: TrackedEpisodeRelease) => {
    try {
      await api.launchVlc(det.chat_id, det.message_id, det.filename);
      addToast({ type: 'success', title: 'Opening in VLC', message: `${det.series_title} ${det.episode_label} (${det.quality_label})` });
    } catch (err: any) {
      addToast({ type: 'error', title: 'VLC Error', message: err.message });
    }
  };

  const handlePlay = (det: TrackedEpisodeRelease) => {
    const videoObj: CinemaVideo = {
      chat_id: det.chat_id,
      message_id: det.message_id,
      filename: det.filename,
      size: det.file_size || 0,
    };
    if (onPlayVideo) {
      onPlayVideo(videoObj);
    } else {
      setPreviewVideo(videoObj);
    }
  };

  const activeDetections = useMemo(
    () =>
      detections
        .filter((d) => d.status !== 'watched')
        .sort((a, b) => a.season - b.season || a.episode_start - b.episode_start || b.updated_at - a.updated_at),
    [detections]
  );

  const watchedCount = useMemo(
    () =>
      detections.filter(
        (d) => d.status === 'watched' && (!selectedRuleFilter || d.rule_id === selectedRuleFilter)
      ).length,
    [detections, selectedRuleFilter]
  );

  const visibleDetections = useMemo(() => {
    const filtered = detections.filter((d) => {
      if (selectedRuleFilter && d.rule_id !== selectedRuleFilter) return false;
      if (!showWatchedHistory && d.status === 'watched') return false;
      return true;
    });
    return [...filtered].sort((a, b) => {
      const aWatched = a.status === 'watched' ? 1 : 0;
      const bWatched = b.status === 'watched' ? 1 : 0;
      if (aWatched !== bWatched) return aWatched - bWatched;
      if (aWatched === 0) {
        return a.season - b.season || a.episode_start - b.episode_start || b.updated_at - a.updated_at;
      }
      return b.updated_at - a.updated_at;
    });
  }, [detections, selectedRuleFilter, showWatchedHistory]);

  const handlePickChat = (chat: ChatItem) => {
    const ch = chat.username ? `@${chat.username}` : String(chat.id);
    setSourceChannels((prev) => (prev.includes(ch) ? prev : [...prev, ch]));
  };

  if (compact) {
    const compactVisible = showAllCompactDetections ? activeDetections : activeDetections.slice(0, 4);
    return (
      <div className="p-2.5 rounded-xl border border-primary/25 bg-card/70 space-y-2 shrink-0">
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => rules.length > 0 && setShowCompactRules((v) => !v)}
            aria-expanded={showCompactRules}
            className={`flex items-center gap-1.5 min-w-0 text-left ${rules.length > 0 ? 'cursor-pointer hover:text-primary' : ''}`}
          >
            <Tv className="w-3.5 h-3.5 text-primary shrink-0" />
            <span className="text-xs font-semibold truncate">Auto Watch Series ({rules.length})</span>
            {rules.length > 0 && (
              showCompactRules ? <ChevronUp className="w-3 h-3 text-muted-foreground shrink-0" /> : <ChevronDown className="w-3 h-3 text-muted-foreground shrink-0" />
            )}
            {activeDetections.length > 0 && (
              <Badge variant="default" className="text-[9px] h-4 px-1.5 shrink-0">
                {activeDetections.length} New
              </Badge>
            )}
          </button>
          <div className="flex items-center gap-1 shrink-0">
            <Button
              size="icon"
              variant="ghost"
              onClick={() => handleScanNow()}
              disabled={scanning || rules.length === 0}
              className="h-6 w-6 cursor-pointer"
              title="Scan Telegram now"
              aria-label="Scan tracked series now"
            >
              <RefreshCw className={`w-3 h-3 ${scanning ? 'animate-spin' : ''}`} />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              onClick={() => {
                if (showAddForm) {
                  resetForm();
                  setShowAddForm(false);
                } else {
                  resetForm();
                  setShowAddForm(true);
                }
              }}
              className="h-6 w-6 cursor-pointer"
              title={showAddForm ? 'Close track series form' : 'Track upcoming series'}
              aria-label={showAddForm ? 'Close track series form' : 'Track upcoming series'}
            >
              {showAddForm ? <X className="w-3 h-3 text-primary" /> : <Plus className="w-3 h-3 text-primary" />}
            </Button>
          </div>
        </div>

        {loadError && (
          <div className="p-2 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive text-[11px] flex items-center justify-between gap-2">
            <span className="truncate">{loadError}</span>
            <Button size="sm" variant="outline" onClick={loadState} className="h-6 px-2 text-[10px] shrink-0 cursor-pointer">
              Retry
            </Button>
          </div>
        )}

        {showAddForm && (
          <form onSubmit={handleSaveRule} className="space-y-1.5 pt-1 border-t border-border/40">
            <Input
              aria-label="Series title"
              placeholder="Show title (e.g. Heart Beat)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="h-7 text-xs"
            />
            <div className="grid grid-cols-2 gap-1.5">
              <Input
                aria-label="Latest seen season"
                type="number"
                min={0}
                placeholder="Season"
                value={lastSeason}
                onChange={(e) => setLastSeason(e.target.value)}
                className="h-7 text-xs"
              />
              <Input
                aria-label="Latest seen episode"
                type="number"
                min={0}
                placeholder="After Ep"
                value={lastEpisode}
                onChange={(e) => setLastEpisode(e.target.value)}
                className="h-7 text-xs"
              />
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              <select
                aria-label="Minimum quality"
                value={minQuality}
                onChange={(e) => setMinQuality(Number(e.target.value))}
                className="h-7 rounded-md border border-input bg-background text-foreground px-1.5 text-[11px] cursor-pointer"
              >
                {MIN_QUALITY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
              <label className="inline-flex items-center gap-1.5 text-[11px] px-1 cursor-pointer">
                <Checkbox checked={autoDownload} onCheckedChange={(v) => setAutoDownload(Boolean(v))} />
                <span>Auto FDM</span>
              </label>
            </div>
            <div className="text-[10px] text-primary/90 font-mono px-0.5">
              {formatNextPreview(lastSeason, lastEpisode)}
            </div>
            <Button type="submit" size="sm" disabled={scanning} className="w-full h-7 text-[11px] cursor-pointer">
              {scanning ? 'Saving & Scanning...' : editingRuleId ? 'Update & Scan Now' : 'Track & Scan Now'}
            </Button>
          </form>
        )}

        {showCompactRules && rules.length > 0 && (
          <div className="space-y-1 pt-1 border-t border-border/40 max-h-44 overflow-y-auto scrollbar-thin">
            {rules.map((rule) => (
              <div key={rule.id} className="flex items-center justify-between gap-1.5 px-2 py-1 rounded-md bg-muted/40 text-[11px]">
                <div className="min-w-0 flex-1 flex items-center gap-1.5">
                  <span className={`font-medium truncate ${rule.enabled ? 'text-foreground' : 'text-muted-foreground line-through'}`}>
                    {rule.title}
                  </span>
                  <span className="text-[9px] font-mono text-primary shrink-0">
                    &gt;{formatCutoffBadge(rule.last_season, rule.last_episode)}
                  </span>
                </div>
                <div className="flex items-center gap-0.5 shrink-0">
                  <button
                    type="button"
                    disabled={busyActionId !== null}
                    onClick={() => startEditRule(rule)}
                    aria-label={`Edit ${rule.title}`}
                    title="Edit target episode & settings"
                    className="p-1 text-muted-foreground hover:text-primary cursor-pointer disabled:opacity-50"
                  >
                    <Pencil className="w-3 h-3" />
                  </button>
                  <button
                    type="button"
                    disabled={busyActionId !== null}
                    onClick={() => handleToggleRuleField(rule, 'enabled')}
                    aria-label={rule.enabled ? `Pause ${rule.title}` : `Resume ${rule.title}`}
                    className="p-1 text-muted-foreground hover:text-foreground cursor-pointer disabled:opacity-50"
                  >
                    {rule.enabled ? <Pause className="w-3 h-3 text-amber-600 dark:text-amber-400" /> : <Play className="w-3 h-3 text-emerald-600 dark:text-emerald-400" />}
                  </button>
                  {confirmDeleteRuleId === rule.id ? (
                    <button
                      type="button"
                      disabled={busyActionId !== null}
                      onClick={() => handleDeleteRule(rule)}
                      className="px-1.5 py-0.5 rounded bg-destructive text-destructive-foreground text-[9px] font-semibold cursor-pointer"
                    >
                      Del
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={busyActionId !== null}
                      onClick={() => setConfirmDeleteRuleId(rule.id)}
                      aria-label={`Remove ${rule.title}`}
                      className="p-1 text-muted-foreground hover:text-destructive cursor-pointer disabled:opacity-50"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {compactVisible.map((det) => (
          <div key={det.id} className="p-2 rounded-lg border border-border/50 bg-background/60 space-y-1.5">
            <div className="flex items-center justify-between gap-1">
              <span className="text-[11px] font-semibold truncate">
                {det.series_title} {det.episode_label}
              </span>
              <Badge variant="outline" className="text-[9px] h-4 px-1 shrink-0 border-primary/30 text-primary">
                {det.quality_label}
              </Badge>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              <Button size="sm" variant="default" onClick={() => handlePlay(det)} className="h-6 text-[10px] flex-1 min-w-[46px] cursor-pointer">
                Play
              </Button>
              <Button size="sm" variant="secondary" onClick={() => handleLaunchVlc(det)} className="h-6 text-[10px] px-2 cursor-pointer">
                VLC
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={busyActionId === `${det.id}_download`}
                onClick={() => handleDetectionAction(det, 'download')}
                className="h-6 text-[10px] px-1.5 cursor-pointer"
                title="Send to FDM"
                aria-label={`Send ${det.series_title} ${det.episode_label} to FDM`}
              >
                <Download className="w-2.5 h-2.5" />
              </Button>
              {!det.saved_to_me && (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busyActionId === `${det.id}_save_me`}
                  onClick={() => handleDetectionAction(det, 'save_me')}
                  className="h-6 text-[10px] px-1.5 cursor-pointer"
                  title="Forward to Saved Messages"
                  aria-label={`Save ${det.series_title} ${det.episode_label} to Saved Messages`}
                >
                  Me
                </Button>
              )}
              <Button
                size="sm"
                variant="outline"
                disabled={busyActionId === `${det.id}_watched`}
                onClick={() => handleDetectionAction(det, 'watched')}
                className="h-6 text-[10px] px-1.5 text-emerald-700 dark:text-emerald-400 cursor-pointer"
                title="Mark watched"
                aria-label={`Mark ${det.series_title} ${det.episode_label} watched`}
              >
                <Check className="w-2.5 h-2.5" />
              </Button>
            </div>
          </div>
        ))}
        {activeDetections.length > 4 && (
          <button
            type="button"
            onClick={() => setShowAllCompactDetections((v) => !v)}
            className="w-full text-center text-[10px] text-primary hover:underline py-0.5 cursor-pointer"
          >
            {showAllCompactDetections ? 'Show fewer' : `Show all ${activeDetections.length} episodes`}
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="p-5 rounded-2xl border border-border/60 bg-card/65 backdrop-blur-md shadow-sm space-y-4">
      {/* Header Row */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0">
            <Tv className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-sm font-semibold text-foreground">Auto Watch Series &amp; Best-Quality Picker</h2>
              <Badge
                variant="outline"
                className={`text-[10px] ${
                  status?.running
                    ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30'
                    : 'bg-muted/50 text-muted-foreground'
                }`}
              >
                {status?.running ? `Live + ${Math.round((status.scan_interval_secs || 300) / 60)}m Auto Scan` : 'Ready'}
              </Badge>
              {status?.last_sweep_at ? (
                <span className="text-[10px] text-muted-foreground font-mono">
                  Last scan {formatTimeAgo(status.last_sweep_at)}
                  {status.last_scan_stats?.scanned_chats ? ` • ${status.last_scan_stats.scanned_chats} chats` : ''}
                </span>
              ) : null}
            </div>
            <p className="text-xs text-muted-foreground mt-0.5">
              Watches live messages, recent &amp; archived chats, and Telegram global search for episodes strictly after your target cutoff.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0 flex-wrap">
          <Button
            variant="outline"
            size="sm"
            onClick={() => handleScanNow()}
            disabled={scanning || rules.length === 0}
            className="h-9 text-xs gap-1.5 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${scanning ? 'animate-spin' : ''}`} />
            <span>{scanning ? 'Scanning...' : 'Scan Now'}</span>
          </Button>
          <Button
            variant="default"
            size="sm"
            onClick={() => {
              if (showAddForm) {
                resetForm();
                setShowAddForm(false);
              } else {
                resetForm();
                setShowAddForm(true);
              }
            }}
            className="h-9 text-xs gap-1.5 cursor-pointer"
          >
            {showAddForm ? <X className="w-3.5 h-3.5" /> : <Plus className="w-3.5 h-3.5" />}
            <span>{showAddForm ? 'Close Form' : 'Track Show'}</span>
          </Button>
        </div>
      </div>

      {loadError && (
        <div className="p-3 rounded-xl bg-destructive/10 border border-destructive/20 text-destructive text-xs flex items-center justify-between gap-2">
          <span className="flex items-center gap-2 min-w-0">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span className="truncate">{loadError}</span>
          </span>
          <Button size="sm" variant="outline" onClick={loadState} className="h-7 px-2.5 text-xs shrink-0 cursor-pointer">
            Retry
          </Button>
        </div>
      )}

      {/* Add / Edit Rule Form */}
      {showAddForm && (
        <form onSubmit={handleSaveRule} className="p-4 rounded-xl border border-primary/30 bg-background/70 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-foreground">
              {editingRuleId ? `Edit Watch Rule: ${title}` : 'Add New Series Watch Rule'}
            </span>
            <span className="text-[11px] font-mono text-primary">
              {formatNextPreview(lastSeason, lastEpisode)}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div className="md:col-span-2 space-y-1">
              <label htmlFor="sw-title" className="text-[11px] font-medium text-muted-foreground">Series / Show Title</label>
              <Input
                id="sw-title"
                placeholder="e.g. Heart Beat"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="sw-season" className="text-[11px] font-medium text-muted-foreground">Target Season</label>
              <Input
                id="sw-season"
                type="number"
                min={0}
                max={99}
                value={lastSeason}
                onChange={(e) => setLastSeason(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="sw-episode" className="text-[11px] font-medium text-muted-foreground">After Episode (Cutoff)</label>
              <Input
                id="sw-episode"
                type="number"
                min={0}
                max={9999}
                value={lastEpisode}
                onChange={(e) => setLastEpisode(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="space-y-1">
              <label htmlFor="sw-pref-q" className="text-[11px] font-medium text-muted-foreground">Quality Picker Mode</label>
              <select
                id="sw-pref-q"
                value={preferredQuality}
                onChange={(e) => setPreferredQuality(Number(e.target.value))}
                className="w-full h-8 rounded-md border border-input bg-background text-foreground px-2.5 text-xs focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer"
              >
                {QUALITY_TARGET_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value} className="bg-card text-foreground">
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label htmlFor="sw-min-q" className="text-[11px] font-medium text-muted-foreground">Minimum Resolution</label>
              <select
                id="sw-min-q"
                value={minQuality}
                onChange={(e) => setMinQuality(Number(e.target.value))}
                className="w-full h-8 rounded-md border border-input bg-background text-foreground px-2.5 text-xs focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer"
              >
                {MIN_QUALITY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value} className="bg-card text-foreground">
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label htmlFor="sw-aliases" className="text-[11px] font-medium text-muted-foreground">Aliases (optional, comma separated)</label>
              <Input
                id="sw-aliases"
                placeholder="e.g. HeartBeat Tamil, HB S03"
                value={aliasesInput}
                onChange={(e) => setAliasesInput(e.target.value)}
                className="h-8 text-xs"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <label htmlFor="sw-auto-notify" className="inline-flex items-center gap-1.5 cursor-pointer">
                <Checkbox id="sw-auto-notify" checked={autoNotify} onCheckedChange={(v) => setAutoNotify(Boolean(v))} />
                <span>UI &amp; Desktop Notify</span>
              </label>
              <label htmlFor="sw-auto-save" className="inline-flex items-center gap-1.5 cursor-pointer">
                <Checkbox id="sw-auto-save" checked={autoSaveMe} onCheckedChange={(v) => setAutoSaveMe(Boolean(v))} />
                <span>Auto-Save to Saved Messages</span>
              </label>
              <label htmlFor="sw-auto-dl" className="inline-flex items-center gap-1.5 cursor-pointer">
                <Checkbox id="sw-auto-dl" checked={autoDownload} onCheckedChange={(v) => setAutoDownload(Boolean(v))} />
                <span>Auto-Download (FDM)</span>
              </label>
              <div className="inline-flex items-center gap-1.5">
                <label htmlFor="sw-wait-win" className="text-muted-foreground">Wait Window:</label>
                <select
                  id="sw-wait-win"
                  value={qualityWaitSecs}
                  onChange={(e) => setQualityWaitSecs(Number(e.target.value))}
                  className="h-7 rounded border border-input bg-background text-foreground px-1.5 text-[11px] focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer"
                >
                  <option value={0} className="bg-card text-foreground">Instant</option>
                  <option value={25} className="bg-card text-foreground">25s Batch Best</option>
                  <option value={60} className="bg-card text-foreground">60s Batch Best</option>
                </select>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setChannelPickerOpen(true)}
                className="h-8 text-xs gap-1 cursor-pointer"
              >
                <Plus className="w-3 h-3" />
                <span>{sourceChannels.length ? `${sourceChannels.length} Chat(s)` : 'Scope Chats (All)'}</span>
              </Button>
              <Button type="submit" size="sm" disabled={scanning} className="h-8 text-xs px-4 cursor-pointer">
                {scanning ? 'Saving & Scanning...' : editingRuleId ? 'Save & Scan Now' : 'Start Watching'}
              </Button>
            </div>
          </div>

          {sourceChannels.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {sourceChannels.map((ch) => (
                <span key={ch} className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-md bg-muted border border-border font-mono">
                  {ch}
                  <button
                    type="button"
                    onClick={() => setSourceChannels((prev) => prev.filter((x) => x !== ch))}
                    aria-label={`Remove ${ch} from watched channels`}
                    title={`Remove ${ch}`}
                    className="text-muted-foreground hover:text-destructive cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </span>
              ))}
            </div>
          )}
        </form>
      )}

      {/* Tracked Rules Summary */}
      {rules.length === 0 ? (
        <div className="p-4 rounded-xl border border-dashed border-border/70 bg-background/40 text-xs text-muted-foreground flex items-center justify-between gap-3">
          <span>No shows tracked yet. Click &quot;Track Show&quot; or &quot;Track Next&quot; from Cinema Web Series to watch upcoming episodes automatically.</span>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {rules.map((rule) => {
            const ruleActiveCount = activeDetections.filter((d) => d.rule_id === rule.id).length;
            const fetchedS = rule.fetched_season ?? rule.last_season;
            const fetchedE = rule.fetched_episode ?? rule.last_episode;
            const hasAdvancedCursor =
              fetchedS > rule.last_season || (fetchedS === rule.last_season && fetchedE > rule.last_episode);
            return (
              <div
                key={rule.id}
                className={`p-3.5 rounded-xl border transition-all space-y-2.5 ${
                  rule.enabled ? 'border-border/70 bg-background/65' : 'border-border/40 bg-background/30 opacity-65'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-xs font-bold text-foreground truncate">{rule.title}</span>
                      <Badge variant="outline" className="text-[10px] font-mono px-1.5 h-4 border-primary/30 text-primary">
                        &gt; {formatCutoffBadge(rule.last_season, rule.last_episode)}
                      </Badge>
                      {hasAdvancedCursor && (
                        <Badge variant="outline" className="text-[9px] font-mono px-1.5 h-4 border-emerald-500/35 text-emerald-700 dark:text-emerald-400">
                          Found {formatCutoffBadge(fetchedS, fetchedE)}
                        </Badge>
                      )}
                      {ruleActiveCount > 0 && (
                        <Badge variant="secondary" className="text-[9px] h-4 px-1.5">
                          {ruleActiveCount} sniffed
                        </Badge>
                      )}
                    </div>
                    <div className="text-[11px] text-muted-foreground mt-0.5 flex items-center gap-1.5 flex-wrap">
                      <span>{rule.preferred_quality ? `${rule.preferred_quality}p target` : 'Auto Best'}</span>
                      {rule.min_quality > 0 && <span>• Min {rule.min_quality}p</span>}
                      <span>• {rule.source_channels.length ? `${rule.source_channels.length} chat(s)` : 'All chats + search'}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <Button
                      size="icon"
                      variant="ghost"
                      onClick={() => handleScanNow(rule.id)}
                      disabled={scanning || busyActionId !== null}
                      className="h-7 w-7 cursor-pointer"
                      title="Scan this show now"
                      aria-label={`Scan ${rule.title} now`}
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${scanning ? 'animate-spin' : ''}`} />
                    </Button>
                    <Button
                      size="icon"
                      variant="ghost"
                      onClick={() => startEditRule(rule)}
                      disabled={busyActionId !== null}
                      className="h-7 w-7 cursor-pointer"
                      title="Edit target episode, quality, or channels"
                      aria-label={`Edit ${rule.title}`}
                    >
                      <Pencil className="w-3.5 h-3.5" />
                    </Button>
                    <Button
                      size="icon"
                      variant="ghost"
                      onClick={() => handleToggleRuleField(rule, 'enabled')}
                      disabled={busyActionId !== null}
                      className="h-7 w-7 cursor-pointer"
                      title={rule.enabled ? 'Pause watcher' : 'Resume watcher'}
                      aria-label={rule.enabled ? `Pause ${rule.title}` : `Resume ${rule.title}`}
                    >
                      {rule.enabled ? <Pause className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" /> : <Play className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />}
                    </Button>
                    {confirmDeleteRuleId === rule.id ? (
                      <div className="flex items-center gap-1">
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={busyActionId === `delete_${rule.id}`}
                          onClick={() => handleDeleteRule(rule)}
                          className="h-7 px-2 text-[10px] cursor-pointer"
                        >
                          Remove
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busyActionId === `delete_${rule.id}`}
                          onClick={() => setConfirmDeleteRuleId(null)}
                          className="h-7 px-1.5 text-[10px] cursor-pointer"
                        >
                          Cancel
                        </Button>
                      </div>
                    ) : (
                      <Button
                        size="icon"
                        variant="ghost"
                        disabled={busyActionId !== null}
                        onClick={() => setConfirmDeleteRuleId(rule.id)}
                        className="h-7 w-7 text-muted-foreground hover:text-destructive cursor-pointer"
                        title="Stop tracking"
                        aria-label={`Stop tracking ${rule.title}`}
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </Button>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-border/30">
                  <button
                    type="button"
                    disabled={busyActionId !== null}
                    onClick={() => handleToggleRuleField(rule, 'auto_notify')}
                    aria-pressed={rule.auto_notify}
                    className={`text-[10px] px-2 py-0.5 rounded-md border inline-flex items-center gap-1 cursor-pointer disabled:opacity-60 ${
                      rule.auto_notify
                        ? 'border-primary/40 bg-primary/10 text-primary'
                        : 'border-border/50 text-muted-foreground'
                    }`}
                  >
                    <Bell className="w-2.5 h-2.5" /> Notify
                  </button>
                  <button
                    type="button"
                    disabled={busyActionId !== null}
                    onClick={() => handleToggleRuleField(rule, 'auto_save_me')}
                    aria-pressed={rule.auto_save_me}
                    className={`text-[10px] px-2 py-0.5 rounded-md border inline-flex items-center gap-1 cursor-pointer disabled:opacity-60 ${
                      rule.auto_save_me
                        ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-400'
                        : 'border-border/50 text-muted-foreground'
                    }`}
                  >
                    <Bookmark className="w-2.5 h-2.5" /> Save to Me
                  </button>
                  <button
                    type="button"
                    disabled={busyActionId !== null}
                    onClick={() => handleToggleRuleField(rule, 'auto_download')}
                    aria-pressed={rule.auto_download}
                    className={`text-[10px] px-2 py-0.5 rounded-md border inline-flex items-center gap-1 cursor-pointer disabled:opacity-60 ${
                      rule.auto_download
                        ? 'border-sky-500/40 bg-sky-500/15 text-sky-700 dark:text-sky-400'
                        : 'border-border/50 text-muted-foreground'
                    }`}
                  >
                    <Download className="w-2.5 h-2.5" /> Auto FDM
                  </button>
                  {ruleActiveCount > 0 && (
                    <button
                      type="button"
                      disabled={busyActionId !== null}
                      onClick={() => handleMarkRuleWatched(rule.id, rule.title)}
                      title="Mark all active episodes watched and advance cutoff"
                      className="text-[10px] px-2 py-0.5 rounded-md border border-emerald-500/30 text-emerald-700 dark:text-emerald-400 hover:bg-emerald-500/10 inline-flex items-center gap-1 cursor-pointer ml-auto"
                    >
                      <CheckCheck className="w-2.5 h-2.5" /> Mark All Watched
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Detected Upcoming Releases & Quality Upgrades */}
      {detections.length > 0 && (
        <div className="space-y-3 pt-2 border-t border-border/40">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 flex-wrap">
              <Sparkles className="w-4 h-4 text-primary" />
              <span className="text-xs font-semibold text-foreground">Fetched Upcoming Episodes &amp; Quality Upgrades</span>
              <Badge variant="secondary" className="text-[10px] h-5 px-2">
                {visibleDetections.length}
              </Badge>
              {rules.length > 1 && (
                <div className="flex items-center gap-1 flex-wrap ml-1">
                  <button
                    type="button"
                    onClick={() => setSelectedRuleFilter(null)}
                    className={`text-[10px] px-2 py-0.5 rounded-full border cursor-pointer ${
                      selectedRuleFilter === null
                        ? 'border-primary bg-primary/10 text-primary font-semibold'
                        : 'border-border/60 text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    All
                  </button>
                  {rules.map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      onClick={() => setSelectedRuleFilter(selectedRuleFilter === r.id ? null : r.id)}
                      className={`text-[10px] px-2 py-0.5 rounded-full border cursor-pointer ${
                        selectedRuleFilter === r.id
                          ? 'border-primary bg-primary/10 text-primary font-semibold'
                          : 'border-border/60 text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      {r.title}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2">
              {watchedCount > 0 && (
                <>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setShowWatchedHistory((v) => !v)}
                    className="h-7 text-[11px] px-2 cursor-pointer"
                  >
                    {showWatchedHistory ? 'Hide Watched' : `Watched (${watchedCount})`}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busyActionId !== null}
                    onClick={handleClearWatched}
                    className="h-7 text-[11px] px-2 text-muted-foreground hover:text-foreground cursor-pointer"
                  >
                    Clear Watched
                  </Button>
                </>
              )}
              {loading && <span className="text-[11px] text-muted-foreground">Refreshing...</span>}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {visibleDetections.map((det) => (
              <div
                key={det.id}
                className={`p-3.5 rounded-xl border space-y-2.5 flex flex-col justify-between transition-all ${
                  det.status === 'watched'
                    ? 'border-border/40 bg-background/30 opacity-60'
                    : det.status === 'upgraded'
                    ? 'border-emerald-500/40 bg-emerald-500/10'
                    : 'border-primary/30 bg-background/70'
                }`}
              >
                <div className="space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <Badge variant="default" className="text-[10px] font-mono h-5 px-1.5 shrink-0">
                        {det.episode_label}
                      </Badge>
                      <span className="text-xs font-bold text-foreground truncate">{det.series_title}</span>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <Badge
                        variant="outline"
                        className={`text-[10px] font-mono shrink-0 ${
                          det.status === 'upgraded'
                            ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-400 bg-emerald-500/15'
                            : 'border-primary/30 text-primary bg-primary/10'
                        }`}
                      >
                        {det.quality_label}
                      </Badge>
                      <button
                        type="button"
                        disabled={busyActionId !== null}
                        onClick={() => handleDismissDetection(det)}
                        title="Dismiss entry"
                        aria-label={`Dismiss ${det.series_title} ${det.episode_label}`}
                        className="p-0.5 text-muted-foreground hover:text-destructive cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  </div>

                  <div className="text-[11px] text-foreground/90 truncate" title={det.filename}>
                    {det.clean_name}
                  </div>

                  <div className="text-[10px] text-muted-foreground flex items-center gap-1.5 flex-wrap">
                    <span className="font-mono text-emerald-700 dark:text-emerald-400">{formatBytes(det.file_size)}</span>
                    <span>•</span>
                    <span className="truncate max-w-[140px]">{det.chat_title || det.chat_id}</span>
                    {det.previous_quality_label && (
                      <span className="text-emerald-700 dark:text-emerald-400 font-medium">
                        • Upgraded from {det.previous_quality_label}
                      </span>
                    )}
                    {det.saved_to_me && <span className="text-emerald-700 dark:text-emerald-400">• Saved to Me</span>}
                    {det.auto_downloaded && <span className="text-sky-700 dark:text-sky-400">• FDM Sent</span>}
                  </div>
                </div>

                <div className="flex items-center gap-1.5 pt-2 border-t border-border/30 flex-wrap">
                  <Button
                    size="sm"
                    variant="default"
                    onClick={() => handlePlay(det)}
                    className="h-7 text-[11px] flex-1 gap-1 cursor-pointer"
                  >
                    <Play className="w-3 h-3 fill-current" /> Play
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => handleLaunchVlc(det)}
                    className="h-7 text-[11px] px-2.5 text-amber-700 dark:text-amber-400 cursor-pointer"
                  >
                    VLC
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={busyActionId === `${det.id}_download`}
                    onClick={() => handleDetectionAction(det, 'download')}
                    className="h-7 text-[11px] px-2.5 gap-1 cursor-pointer"
                    title="Send to Download Manager"
                  >
                    <Download className="w-3 h-3" /> FDM
                  </Button>
                  {!det.saved_to_me && (
                    <Button
                      size="icon"
                      variant="outline"
                      disabled={busyActionId === `${det.id}_save_me`}
                      onClick={() => handleDetectionAction(det, 'save_me')}
                      className="h-7 w-7 cursor-pointer"
                      title="Save to Saved Messages"
                      aria-label={`Save ${det.series_title} ${det.episode_label} to Saved Messages`}
                    >
                      <Bookmark className="w-3 h-3" />
                    </Button>
                  )}
                  {det.status !== 'watched' && (
                    <Button
                      size="icon"
                      variant="outline"
                      disabled={busyActionId === `${det.id}_watched`}
                      onClick={() => handleDetectionAction(det, 'watched')}
                      className="h-7 w-7 text-emerald-700 dark:text-emerald-400 cursor-pointer"
                      title="Mark watched & advance episode cutoff"
                      aria-label={`Mark ${det.series_title} ${det.episode_label} watched`}
                    >
                      <Check className="w-3.5 h-3.5" />
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <ChatPickerModal
        open={isChannelPickerOpen}
        onOpenChange={setChannelPickerOpen}
        onSelect={handlePickChat}
      />

      {!onPlayVideo && (
        <VideoPlayerModal
          video={previewVideo}
          open={Boolean(previewVideo)}
          onOpenChange={(open) => !open && setPreviewVideo(null)}
        />
      )}
    </div>
  );
};
