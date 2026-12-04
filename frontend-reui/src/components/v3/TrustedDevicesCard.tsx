import React, { useEffect, useState } from 'react';
import { api } from '@/services/api';
import type { V3DeviceInfo } from '@/types';
import { useApp } from '@/context/AppContext';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Laptop,
  Smartphone,
  ShieldCheck,
  ShieldAlert,
  Trash2,
  CheckCircle,
  Loader2,
  AlertCircle,
} from 'lucide-react';

export const TrustedDevicesCard: React.FC = () => {
  const { addToast } = useApp();
  const [devices, setDevices] = useState<V3DeviceInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [confirmRevokeId, setConfirmRevokeId] = useState<string | null>(null);
  const [challengeCode, setChallengeCode] = useState<{ [deviceId: string]: string }>({});

  const fetchDevicesData = async () => {
    const res = await api.v3GetDevices();
    let codeMap: { [id: string]: string } | null = null;
    try {
      const pending = await api.v3GetPendingDevices();
      const map: { [id: string]: string } = {};
      for (const p of pending) {
        if (p.challenge_code) {
          map[p.id] = p.challenge_code;
        }
      }
      codeMap = map;
    } catch {
      // Optional pending lookup
    }
    return { res, codeMap };
  };

  const loadDevices = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const { res, codeMap } = await fetchDevicesData();
      setDevices(res);
      if (codeMap) {
        setChallengeCode((prev) => ({ ...codeMap, ...prev }));
      }
    } catch (e: any) {
      setLoadError(e?.message || 'Failed to load trusted devices.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const { res, codeMap } = await fetchDevicesData();
        if (!active) return;
        setDevices(res);
        if (codeMap) {
          setChallengeCode((prev) => ({ ...codeMap, ...prev }));
        }
      } catch (e: any) {
        if (active) setLoadError(e?.message || 'Failed to load trusted devices.');
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleApprove = async (deviceId: string) => {
    setActionLoading(deviceId);
    try {
      const code = challengeCode[deviceId];
      await api.v3ApproveDevice(deviceId, code);
      addToast({ type: 'success', title: 'Device Approved', message: 'Device added to trusted list.' });
      await loadDevices();
    } catch (e: any) {
      addToast({ type: 'error', title: 'Approval Failed', message: e?.message || 'Failed to approve device.' });
    } finally {
      setActionLoading(null);
    }
  };

  const handleRevoke = async (deviceId: string) => {
    setConfirmRevokeId(null);
    setActionLoading(deviceId);
    try {
      await api.v3RevokeDevice(deviceId);
      addToast({ type: 'info', title: 'Device Revoked', message: 'All sessions on this device were terminated.' });
      await loadDevices();
    } catch (e: any) {
      addToast({ type: 'error', title: 'Revoke Failed', message: e?.message || 'Failed to revoke device.' });
    } finally {
      setActionLoading(null);
    }
  };

  return (
    <div className="bg-card border border-border text-card-foreground rounded-2xl p-6 shadow-sm">
      <div className="flex items-center justify-between pb-4 border-b border-border">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-purple-500/10 text-purple-600 dark:text-purple-400 flex items-center justify-center shrink-0">
            <ShieldCheck className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h3 className="font-semibold text-foreground">Trusted Devices</h3>
            <p className="text-xs text-muted-foreground">
              Approved phones, browsers, and PCs with persistent access to your workspace.
            </p>
          </div>
        </div>
      </div>

      <div className="mt-4 space-y-3">
        {loading && (
          <div className="flex items-center justify-center py-8 text-muted-foreground text-xs">
            <Loader2 className="w-5 h-5 animate-spin mr-2" />
            Loading devices...
          </div>
        )}

        {!loading && loadError && (
          <div className="p-3 rounded-xl bg-destructive/10 border border-destructive/20 text-destructive text-xs flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 min-w-0">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span className="truncate">{loadError}</span>
            </span>
            <Button size="sm" variant="outline" onClick={loadDevices} className="h-7 px-2.5 text-xs shrink-0 cursor-pointer">
              Retry
            </Button>
          </div>
        )}

        {!loading && !loadError && devices.length === 0 && (
          <div className="text-center py-8 text-muted-foreground text-xs">
            No devices registered.
          </div>
        )}

        {!loading &&
          devices.map((dev) => (
            <div
              key={dev.id}
              className="flex flex-col sm:flex-row sm:items-center justify-between p-3.5 bg-muted/40 border border-border rounded-xl gap-3"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-9 h-9 rounded-full bg-accent text-accent-foreground flex items-center justify-center shrink-0">
                  {dev.display_name.toLowerCase().includes('mobile') || dev.display_name.toLowerCase().includes('phone') ? (
                    <Smartphone className="w-4 h-4" />
                  ) : (
                    <Laptop className="w-4 h-4" />
                  )}
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-sm text-foreground truncate">{dev.display_name}</span>
                    {dev.is_current && (
                      <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 text-[10px]">
                        This Device
                      </Badge>
                    )}
                    {dev.verified ? (
                      <Badge className="bg-blue-500/15 text-blue-700 dark:text-blue-400 border-blue-500/30 text-[10px] gap-1">
                        <CheckCircle className="w-2.5 h-2.5" />
                        Verified
                      </Badge>
                    ) : (
                      <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30 text-[10px] gap-1">
                        <ShieldAlert className="w-2.5 h-2.5" />
                        Pending Approval
                      </Badge>
                    )}
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Added: {new Date(dev.created_at).toLocaleDateString()}
                    {dev.last_seen_at && ` • Last seen: ${new Date(dev.last_seen_at).toLocaleTimeString()}`}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2 self-end sm:self-auto shrink-0">
                {!dev.verified && (
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      placeholder="6-digit code"
                      aria-label={`Verification code for ${dev.display_name}`}
                      maxLength={6}
                      value={challengeCode[dev.id] || ''}
                      onChange={(e) =>
                        setChallengeCode((prev) => ({ ...prev, [dev.id]: e.target.value }))
                      }
                      className="w-24 bg-background border border-input rounded-lg px-2 py-1 text-xs text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-primary text-center font-mono"
                    />
                    <Button
                      size="sm"
                      onClick={() => handleApprove(dev.id)}
                      disabled={actionLoading === dev.id}
                      className="text-xs cursor-pointer"
                    >
                      Approve
                    </Button>
                  </div>
                )}

                {confirmRevokeId === dev.id ? (
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="destructive"
                      onClick={() => handleRevoke(dev.id)}
                      disabled={actionLoading === dev.id}
                      className="h-7 px-2 text-xs cursor-pointer"
                    >
                      {actionLoading === dev.id ? '...' : 'Confirm'}
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setConfirmRevokeId(null)}
                      disabled={actionLoading === dev.id}
                      className="h-7 px-2 text-xs cursor-pointer"
                    >
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setConfirmRevokeId(dev.id)}
                    disabled={actionLoading === dev.id}
                    aria-label={`Revoke ${dev.display_name}`}
                    className="text-xs text-destructive hover:text-destructive hover:bg-destructive/10 p-2 cursor-pointer"
                  >
                    <Trash2 className="w-4 h-4" />
                  </Button>
                )}
              </div>
            </div>
          ))}
      </div>
    </div>
  );
};
