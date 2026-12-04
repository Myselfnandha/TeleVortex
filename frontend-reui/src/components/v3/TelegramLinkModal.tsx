import React, { useCallback, useState, useEffect, useRef } from 'react';
import { api } from '@/services/api';
import type { V3LinkAttempt } from '@/types';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { QrCode, Lock, CheckCircle2, AlertCircle, Loader2, Smartphone } from 'lucide-react';
import {
  QrExpiryBar,
  QrScannedOverlay,
  TwoFactorStatusBanner,
} from '@/components/QrStatusIndicator';
import { useQrCountdown } from '@/hooks/useQrCountdown';

interface TelegramLinkModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
  defaultRole?: 'primary' | 'turbo';
}

export const TelegramLinkModal: React.FC<TelegramLinkModalProps> = ({
  isOpen,
  onClose,
  onSuccess,
  defaultRole = 'primary',
}) => {
  const [role, setRole] = useState<'primary' | 'turbo'>(defaultRole);
  const [attempt, setAttempt] = useState<V3LinkAttempt | null>(null);
  const [loading, setLoading] = useState(false);
  const [twoFaPassword, setTwoFaPassword] = useState('');
  const [twoFaLoading, setTwoFaLoading] = useState(false);
  const [twoFaVerifying, setTwoFaVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const successTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const attemptSeqRef = useRef(0);
  const currentAttemptIdRef = useRef<string | null>(null);
  const mountedRef = useRef(true);

  const isV3QrActive =
    isOpen &&
    !loading &&
    Boolean(attempt?.qr_data_uri) &&
    ['CREATED', 'QR_PENDING'].includes(attempt?.state || '');

  const { remainingSecs, totalSecs, progressPct } = useQrCountdown({
    active: isV3QrActive,
    expiresAt: attempt?.expires_at ?? null,
    expiresIn: attempt?.expires_in ?? null,
  });

  const stopPolling = useCallback(() => {
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
    if (successTimerRef.current) {
      clearTimeout(successTimerRef.current);
      successTimerRef.current = null;
    }
  }, []);

  const bumpAttemptSeq = useCallback(() => {
    attemptSeqRef.current += 1;
    return attemptSeqRef.current;
  }, []);

  const startPolling = useCallback(
    (attemptId: string, seq: number) => {
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
      }
      pollIntervalRef.current = setInterval(async () => {
        if (!mountedRef.current || seq !== attemptSeqRef.current) {
          stopPolling();
          return;
        }
        try {
          const updated = await api.v3GetLinkAttempt(attemptId);
          if (!mountedRef.current || seq !== attemptSeqRef.current) return;
          setAttempt(updated);

          if (updated.state === 'LINKED') {
            currentAttemptIdRef.current = null;
            if (pollIntervalRef.current) {
              clearInterval(pollIntervalRef.current);
              pollIntervalRef.current = null;
            }
            setTwoFaVerifying(false);
            successTimerRef.current = setTimeout(() => {
              if (!mountedRef.current) return;
              onSuccess();
              onClose();
            }, 1500);
          } else if (['FAILED', 'CANCELLED', 'EXPIRED'].includes(updated.state)) {
            currentAttemptIdRef.current = null;
            if (pollIntervalRef.current) {
              clearInterval(pollIntervalRef.current);
              pollIntervalRef.current = null;
            }
            setTwoFaVerifying(false);
            if (updated.error_message) {
              setError(updated.error_message);
            }
          } else if (updated.state !== '2FA_REQUIRED') {
            setTwoFaVerifying(false);
          }
        } catch (e: any) {
          if (!mountedRef.current || seq !== attemptSeqRef.current) return;
          if (pollIntervalRef.current) {
            clearInterval(pollIntervalRef.current);
            pollIntervalRef.current = null;
          }
          setError(e?.message || 'Error tracking linking status.');
        }
      }, 1500);
    },
    [onClose, onSuccess, stopPolling],
  );

  const startAttempt = useCallback(
    async (targetRole: 'primary' | 'turbo') => {
      const seq = bumpAttemptSeq();
      stopPolling();
      if (currentAttemptIdRef.current) {
        api.v3CancelLinkAttempt(currentAttemptIdRef.current).catch(() => {});
        currentAttemptIdRef.current = null;
      }
      setLoading(true);
      setError(null);
      setTwoFaPassword('');
      setTwoFaVerifying(false);

      try {
        const newAttempt = await api.v3StartLinkAttempt(targetRole);
        if (!mountedRef.current || seq !== attemptSeqRef.current) {
          api.v3CancelLinkAttempt(newAttempt.id).catch(() => {});
          return;
        }
        currentAttemptIdRef.current = newAttempt.id;
        setAttempt(newAttempt);
        setLoading(false);
        startPolling(newAttempt.id, seq);
      } catch (e: any) {
        if (!mountedRef.current || seq !== attemptSeqRef.current) return;
        setLoading(false);
        setError(e?.message || 'Failed to initialize Telegram QR link.');
      }
    },
    [bumpAttemptSeq, startPolling, stopPolling],
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      bumpAttemptSeq();
      stopPolling();
    };
  }, [bumpAttemptSeq, stopPolling]);

  const [prevOpen, setPrevOpen] = useState(isOpen);
  if (isOpen && !prevOpen) {
    setPrevOpen(true);
    setRole(defaultRole);
    setAttempt(null);
    setError(null);
    setTwoFaVerifying(false);
  } else if (!isOpen && prevOpen) {
    setPrevOpen(false);
  }

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null;
    if (isOpen) {
      timer = setTimeout(() => {
        void startAttempt(defaultRole);
      }, 0);
    } else {
      bumpAttemptSeq();
      stopPolling();
      if (currentAttemptIdRef.current) {
        api.v3CancelLinkAttempt(currentAttemptIdRef.current).catch(() => {});
        currentAttemptIdRef.current = null;
      }
    }
    return () => {
      if (timer) clearTimeout(timer);
      bumpAttemptSeq();
      stopPolling();
    };
  }, [isOpen, defaultRole, bumpAttemptSeq, startAttempt, stopPolling]);

  const handle2FASubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!attempt || !twoFaPassword || twoFaLoading || twoFaVerifying) return;

    setTwoFaLoading(true);
    setTwoFaVerifying(true);
    setError(null);
    try {
      await api.v3Submit2FA(attempt.id, twoFaPassword);
      setTwoFaPassword('');
    } catch (e: any) {
      setTwoFaVerifying(false);
      setError(e?.message || 'Failed to submit 2FA password.');
    } finally {
      setTwoFaLoading(false);
    }
  };

  const handleCancel = () => {
    attemptSeqRef.current++;
    stopPolling();
    const activeId = currentAttemptIdRef.current || attempt?.id;
    const activeState = attempt?.state || '';
    currentAttemptIdRef.current = null;
    if (activeId && !['LINKED', 'FAILED', 'CANCELLED', 'EXPIRED'].includes(activeState)) {
      api.v3CancelLinkAttempt(activeId).catch(() => {});
    }
    onClose();
  };

  return (
    <Dialog open={isOpen} onOpenChange={(val) => { if (!val) handleCancel(); }}>
      <DialogContent className="sm:max-w-md bg-card border-border text-card-foreground">
        <DialogHeader className="pb-4 border-b border-border">
          <div className="flex items-center gap-2.5 pr-6">
            <div className="w-8 h-8 rounded-lg bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0">
              <QrCode className="w-4 h-4" />
            </div>
            <div>
              <DialogTitle className="font-semibold text-base text-foreground">
                Link Telegram Account
              </DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground">
                Scan QR in Telegram App: Settings → Devices
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        {/* Role Toggle */}
        <div className="mt-1 flex gap-2">
          <Button
            type="button"
            variant={role === 'primary' ? 'default' : 'outline'}
            size="sm"
            className="flex-1 text-xs cursor-pointer"
            onClick={() => {
              setRole('primary');
              startAttempt('primary');
            }}
            disabled={loading}
          >
            Primary Account
          </Button>
          <Button
            type="button"
            variant={role === 'turbo' ? 'default' : 'outline'}
            size="sm"
            className="flex-1 text-xs cursor-pointer"
            onClick={() => {
              setRole('turbo');
              startAttempt('turbo');
            }}
            disabled={loading}
          >
            Turbo Account (Secondary)
          </Button>
        </div>

        {/* Content Body */}
        <div className="my-3 flex flex-col items-center justify-center min-h-[260px]">
          {loading && (
            <div className="flex flex-col items-center gap-3 text-muted-foreground">
              <Loader2 className="w-8 h-8 animate-spin text-emerald-600 dark:text-emerald-400" />
              <span className="text-sm">Generating secure QR code...</span>
            </div>
          )}

          {!loading && attempt?.state === 'LINKED' && (
            <div className="flex flex-col items-center gap-3 text-emerald-600 dark:text-emerald-400 animate-in zoom-in-95 duration-200">
              <CheckCircle2 className="w-16 h-16" />
              <span className="text-lg font-medium text-foreground">Telegram Account Linked!</span>
              <p className="text-xs text-muted-foreground">
                {attempt.username ? `@${attempt.username}` : `ID: ${attempt.telegram_user_id}`}
              </p>
            </div>
          )}

          {!loading && attempt?.state === '2FA_REQUIRED' && (
            <form onSubmit={handle2FASubmit} className="w-full flex flex-col items-center gap-4">
              <div className="w-12 h-12 rounded-full bg-amber-500/15 text-amber-600 dark:text-amber-400 flex items-center justify-center">
                <Lock className="w-6 h-6" />
              </div>
              <div className="text-center">
                <h4 className="font-semibold text-foreground">Two-Step Verification</h4>
                <p className="text-xs text-muted-foreground mt-1">
                  Enter your Telegram cloud password to complete linking.
                </p>
              </div>
              <div className="w-full">
                <TwoFactorStatusBanner fromQr loading={twoFaLoading || twoFaVerifying} />
              </div>
              <input
                type="password"
                aria-label="Telegram 2FA cloud password"
                value={twoFaPassword}
                onChange={(e) => setTwoFaPassword(e.target.value)}
                placeholder="Cloud Password"
                className="w-full bg-background border border-input rounded-xl px-4 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-primary disabled:opacity-60"
                disabled={twoFaLoading || twoFaVerifying}
                autoFocus
                required
              />
              <div className="flex gap-2 w-full">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => startAttempt(role)}
                  disabled={twoFaLoading || twoFaVerifying}
                  className="w-1/3 text-xs cursor-pointer"
                >
                  Restart QR
                </Button>
                <Button type="submit" disabled={twoFaLoading || twoFaVerifying || !twoFaPassword} className="w-2/3 text-xs gap-1.5 cursor-pointer">
                  {(twoFaLoading || twoFaVerifying) && <Loader2 className="w-4 h-4 animate-spin" />}
                  <span>{twoFaLoading || twoFaVerifying ? 'Verifying 2FA...' : 'Verify & Link'}</span>
                </Button>
              </div>
            </form>
          )}

          {!loading && attempt?.qr_data_uri && ['CREATED', 'QR_PENDING', 'TELEGRAM_AUTHENTICATING'].includes(attempt.state) && (
            <div className="flex flex-col items-center gap-3 w-full">
              <div className="relative p-3 bg-white rounded-2xl shadow-inner border border-border">
                <img
                  src={attempt.qr_data_uri}
                  alt="Telegram QR Login"
                  className="w-48 h-48 rounded-lg"
                />
                {attempt.state === 'TELEGRAM_AUTHENTICATING' && (
                  <QrScannedOverlay
                    title="QR Code Scanned!"
                    subtitle="Authorizing on Telegram app..."
                  />
                )}
              </div>

              <QrExpiryBar
                remainingSecs={remainingSecs}
                totalSecs={totalSecs}
                progressPct={progressPct}
                scanned={attempt.state === 'TELEGRAM_AUTHENTICATING'}
              />

              <div className="flex items-center gap-1.5 text-muted-foreground text-xs">
                <Smartphone className="w-3.5 h-3.5 shrink-0" />
                <span>Open Telegram → Settings → Devices → Link Desktop Device</span>
              </div>
            </div>
          )}

          {error && (
            <div className="mt-4 p-3 bg-destructive/10 border border-destructive/20 rounded-xl text-destructive text-xs flex items-start gap-2 w-full">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex justify-end gap-2 pt-3 border-t border-border">
          <Button variant="outline" size="sm" onClick={handleCancel} className="text-xs cursor-pointer">
            Close
          </Button>
          {attempt && ['FAILED', 'EXPIRED', 'CANCELLED'].includes(attempt.state) && (
            <Button size="sm" onClick={() => startAttempt(role)} className="text-xs cursor-pointer">
              Try Again
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
