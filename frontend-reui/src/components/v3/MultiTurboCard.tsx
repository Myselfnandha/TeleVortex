import React, { useCallback, useEffect, useState } from 'react';
import { api, ApiRequestError, toContextualError } from '@/services/api';
import type { V3TurboStatus } from '@/types';
import { useApp } from '@/context/AppContext';
import { ErrorStateBanner, type ContextualErrorInfo } from '@/components/ErrorStateBanner';
import { Badge } from '@/components/ui/badge';
import {
  Zap,
  Gauge,
  Clock,
  CheckCircle2,
  AlertTriangle,
  Loader2,
  Server,
} from 'lucide-react';

export const MultiTurboCard: React.FC = () => {
  const { addToast } = useApp();
  const [turboStatus, setTurboStatus] = useState<V3TurboStatus | null>(null);
  const [changingMode, setChangingMode] = useState<string | null>(null);
  const [statusError, setStatusError] = useState<ContextualErrorInfo | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const res = await api.v3GetTurboStatus();
      setTurboStatus(res);
      setStatusError(null);
    } catch (err) {
      if (!(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
        setStatusError(toContextualError(err, 'Adaptive Multi-Turbo Pool', 'Failed to refresh Multi-Turbo worker telemetry.'));
      }
    }
  }, []);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const res = await api.v3GetTurboStatus();
        if (active) {
          setTurboStatus(res);
          setStatusError(null);
        }
      } catch (err) {
        if (active && !(err instanceof ApiRequestError && (err.status === 401 || err.status === 403))) {
          setStatusError(toContextualError(err, 'Adaptive Multi-Turbo Pool', 'Failed to poll Multi-Turbo worker telemetry.'));
        }
      }
    };
    void poll();
    const interval = setInterval(() => {
      void poll();
    }, 4000);
    return () => {
      active = false;
      clearInterval(interval);
    };
  }, []);

  const handleSetMode = async (mode: 'off' | 'balanced' | 'adaptive' | 'maximum') => {
    if (changingMode !== null) return;
    setChangingMode(mode);
    try {
      await api.v3SetTurboMode(mode);
      await loadStatus();
    } catch (e: any) {
      addToast({ type: 'error', title: 'Turbo Mode Error', message: e?.message || 'Failed to update Turbo mode.' });
    } finally {
      setChangingMode(null);
    }
  };

  const getModeColor = (mode: string) => {
    switch (mode) {
      case 'maximum':
        return 'bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30';
      case 'adaptive':
        return 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30';
      case 'balanced':
        return 'bg-blue-500/15 text-blue-700 dark:text-blue-400 border-blue-500/30';
      default:
        return 'bg-muted text-muted-foreground border-border';
    }
  };

  const effectiveMode = turboStatus?.mode ?? 'adaptive';

  return (
    <div className="bg-card border border-border text-card-foreground rounded-2xl p-6 shadow-sm space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between pb-4 border-b border-border gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-amber-500/10 text-amber-600 dark:text-amber-400 flex items-center justify-center shrink-0">
            <Zap className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="font-semibold text-foreground">Adaptive Multi-Turbo</h3>
              <Badge className={`text-[10px] uppercase tracking-wider ${getModeColor(effectiveMode)}`}>
                {effectiveMode}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              Parallel multi-account MTProto downloads with dynamic EWMA latency routing.
            </p>
          </div>
        </div>

        {/* Mode Selector Buttons */}
        <div className="flex items-center bg-muted/60 p-1 rounded-xl border border-border self-start sm:self-auto shrink-0 flex-wrap">
          {(['off', 'balanced', 'adaptive', 'maximum'] as const).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => handleSetMode(m)}
              disabled={changingMode !== null}
              aria-pressed={effectiveMode === m}
              className={`px-3 py-1.5 text-xs font-medium rounded-lg capitalize transition-all cursor-pointer ${
                effectiveMode === m
                  ? 'bg-card text-foreground shadow-xs border border-border/60'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              {changingMode === m ? <Loader2 className="w-3.5 h-3.5 animate-spin inline" /> : m}
            </button>
          ))}
        </div>
      </div>

      {/* Workers Grid */}
      <div className="space-y-3">
        {statusError && (
          <ErrorStateBanner
            compact
            error={statusError}
            onRetry={() => void loadStatus()}
          />
        )}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground px-1">
          <span className="flex items-center gap-1.5 font-medium">
            <Server className="w-3.5 h-3.5 text-muted-foreground" />
            Active Workers ({turboStatus?.workers.length || 0}/3)
          </span>
          <span className="text-[11px] text-muted-foreground">Auto-balanced via EWMA latency</span>
        </div>

        {(!turboStatus || turboStatus.workers.length === 0) && (
          <div className="p-6 border border-border rounded-xl bg-muted/30 text-center text-xs text-muted-foreground">
            No Turbo workers active. Link Telegram accounts in Account Manager to enable parallel acceleration.
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {turboStatus?.workers.map((worker) => (
            <div
              key={worker.account_id}
              className="p-4 bg-muted/40 border border-border rounded-xl space-y-3 relative overflow-hidden"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-mono text-xs text-foreground font-semibold truncate">
                    ID: {worker.telegram_user_id}
                  </span>
                  <Badge
                    className={
                      worker.role === 'primary'
                        ? 'bg-blue-500/15 text-blue-700 dark:text-blue-400 border-blue-500/30 text-[9px]'
                        : 'bg-purple-500/15 text-purple-700 dark:text-purple-400 border-purple-500/30 text-[9px]'
                    }
                  >
                    {worker.role}
                  </Badge>
                </div>
                {worker.is_cooling_down ? (
                  <Badge className="bg-destructive/15 text-destructive border-destructive/30 text-[9px] gap-1 animate-pulse shrink-0">
                    <AlertTriangle className="w-2.5 h-2.5" />
                    Cooldown {Math.round(worker.cooldown_remaining_s)}s
                  </Badge>
                ) : (
                  <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 text-[9px] gap-1 shrink-0">
                    <CheckCircle2 className="w-2.5 h-2.5" />
                    Ready
                  </Badge>
                )}
              </div>

              <div className="grid grid-cols-2 gap-2 text-[11px] pt-2 border-t border-border">
                <div className="bg-background/80 p-2 rounded-lg border border-border/60">
                  <div className="text-muted-foreground flex items-center gap-1">
                    <Clock className="w-3 h-3" /> Latency
                  </div>
                  <div className="font-mono text-foreground font-medium mt-0.5">
                    {worker.ewma_latency_ms} ms
                  </div>
                </div>
                <div className="bg-background/80 p-2 rounded-lg border border-border/60">
                  <div className="text-muted-foreground flex items-center gap-1">
                    <Gauge className="w-3 h-3" /> Speed
                  </div>
                  <div className="font-mono text-emerald-700 dark:text-emerald-400 font-medium mt-0.5">
                    {worker.ewma_throughput_mbs} MB/s
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between text-[10px] text-muted-foreground pt-1">
                <span>In-flight: {worker.active_in_flight} chunks</span>
                <span>Fetched: {(worker.total_bytes_fetched / (1024 * 1024)).toFixed(1)} MB</span>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
