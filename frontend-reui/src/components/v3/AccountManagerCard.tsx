import React, { useCallback, useEffect, useState } from 'react';
import { api } from '@/services/api';
import type { V3TelegramAccount } from '@/types';
import { useApp } from '@/context/AppContext';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { TelegramLinkModal } from '@/components/v3/TelegramLinkModal';
import {
  Users,
  Plus,
  Trash2,
  Star,
  ShieldAlert,
  Loader2,
  Zap,
  AlertCircle,
} from 'lucide-react';

export const AccountManagerCard: React.FC = () => {
  const { addToast } = useApp();
  const [accounts, setAccounts] = useState<V3TelegramAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [linkModalOpen, setLinkModalOpen] = useState(false);
  const [linkRole, setLinkRole] = useState<'primary' | 'turbo'>('primary');
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [confirmUnlinkId, setConfirmUnlinkId] = useState<string | null>(null);

  const loadAccounts = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await api.v3GetAccounts();
      setAccounts(res);
    } catch (e: any) {
      setLoadError(e?.message || 'Failed to load linked accounts.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const res = await api.v3GetAccounts();
        if (active) setAccounts(res);
      } catch (e: any) {
        if (active) setLoadError(e?.message || 'Failed to load linked accounts.');
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handleUnlink = async (accountId: string) => {
    setConfirmUnlinkId(null);
    setActionLoading(accountId);
    try {
      await api.v3UnlinkAccount(accountId);
      addToast({ type: 'info', title: 'Account Unlinked', message: 'Telegram session removed.' });
      await loadAccounts();
    } catch (e: any) {
      addToast({ type: 'error', title: 'Unlink Failed', message: e?.message || 'Failed to unlink account.' });
    } finally {
      setActionLoading(null);
    }
  };

  const handleSetPrimary = async (accountId: string) => {
    setActionLoading(accountId);
    try {
      await api.v3SetPrimaryAccount(accountId);
      addToast({ type: 'success', title: 'Primary Updated', message: 'Active primary Telegram account switched.' });
      await loadAccounts();
    } catch (e: any) {
      addToast({ type: 'error', title: 'Update Failed', message: e?.message || 'Failed to set primary account.' });
    } finally {
      setActionLoading(null);
    }
  };

  const hasPrimary = accounts.some((a) => a.role === 'primary' && (a.status === 'linked' || a.status === 'active'));
  const canAddMore = accounts.length < 3;

  return (
    <div className="bg-card border border-border text-card-foreground rounded-2xl p-6 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-border">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-10 h-10 rounded-xl bg-sky-500/10 text-sky-600 dark:text-sky-400 flex items-center justify-center shrink-0">
            <Users className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <h3 className="font-semibold text-foreground">Linked Telegram Accounts</h3>
            <p className="text-xs text-muted-foreground">
              Manage primary MTProto identity and secondary Turbo acceleration accounts (max 3).
            </p>
          </div>
        </div>

        {canAddMore && (
          <Button
            size="sm"
            onClick={() => {
              setLinkRole(hasPrimary ? 'turbo' : 'primary');
              setLinkModalOpen(true);
            }}
            className="text-xs gap-1.5 cursor-pointer shrink-0"
          >
            <Plus className="w-4 h-4" />
            Link Account
          </Button>
        )}
      </div>

      <div className="mt-4 space-y-3">
        {loading && (
          <div className="flex items-center justify-center py-8 text-muted-foreground text-xs">
            <Loader2 className="w-5 h-5 animate-spin mr-2" />
            Loading accounts...
          </div>
        )}

        {!loading && loadError && (
          <div className="p-3 rounded-xl bg-destructive/10 border border-destructive/20 text-destructive text-xs flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 min-w-0">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span className="truncate">{loadError}</span>
            </span>
            <Button size="sm" variant="outline" onClick={loadAccounts} className="h-7 px-2.5 text-xs shrink-0 cursor-pointer">
              Retry
            </Button>
          </div>
        )}

        {!loading && !loadError && accounts.length === 0 && (
          <div className="text-center py-8 text-muted-foreground text-xs">
            No Telegram accounts linked yet. Click &quot;Link Account&quot; above to get started.
          </div>
        )}

        {!loading &&
          accounts.map((acc) => {
            const label = acc.first_name || acc.username || `User ${acc.telegram_user_id}`;
            return (
              <div
                key={acc.id}
                className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 bg-muted/40 border border-border rounded-xl hover:border-border/90 transition-colors"
              >
                <div className="flex items-center gap-3 min-w-0">
                  <div className="w-9 h-9 rounded-full bg-accent text-accent-foreground flex items-center justify-center text-sm font-semibold shrink-0">
                    {(acc.first_name || acc.username || 'TG')[0].toUpperCase()}
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-medium text-sm text-foreground truncate">
                        {label}
                      </span>
                      {acc.username && (
                        <span className="text-xs text-muted-foreground">@{acc.username}</span>
                      )}
                      {acc.role === 'primary' ? (
                        <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 text-[10px]">
                          Primary
                        </Badge>
                      ) : (
                        <Badge className="bg-amber-500/15 text-amber-700 dark:text-amber-400 border-amber-500/30 text-[10px] gap-1">
                          <Zap className="w-2.5 h-2.5" />
                          Turbo
                        </Badge>
                      )}
                      {acc.status === 'relink_required' && (
                        <Badge className="bg-destructive/15 text-destructive border-destructive/30 text-[10px] gap-1">
                          <ShieldAlert className="w-2.5 h-2.5" />
                          Relink Required
                        </Badge>
                      )}
                    </div>
                    <p className="text-[11px] text-muted-foreground mt-0.5">
                      ID: {acc.telegram_user_id} • Linked: {new Date(acc.created_at).toLocaleDateString()}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2 self-end sm:self-auto shrink-0">
                  {acc.role === 'turbo' && (acc.status === 'linked' || acc.status === 'active') && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleSetPrimary(acc.id)}
                      disabled={actionLoading === acc.id}
                      className="text-xs text-muted-foreground hover:text-foreground cursor-pointer"
                    >
                      <Star className="w-3.5 h-3.5 mr-1" />
                      Make Primary
                    </Button>
                  )}
                  {acc.status === 'relink_required' && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setLinkRole(acc.role);
                        setLinkModalOpen(true);
                      }}
                      className="text-xs text-amber-700 dark:text-amber-400 border-amber-500/30 hover:bg-amber-500/10 cursor-pointer"
                    >
                      Relink Now
                    </Button>
                  )}
                  {confirmUnlinkId === acc.id ? (
                    <div className="flex items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => handleUnlink(acc.id)}
                        disabled={actionLoading === acc.id}
                        className="h-7 px-2 text-xs cursor-pointer"
                      >
                        {actionLoading === acc.id ? '...' : 'Confirm'}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setConfirmUnlinkId(null)}
                        disabled={actionLoading === acc.id}
                        className="h-7 px-2 text-xs cursor-pointer"
                      >
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => setConfirmUnlinkId(acc.id)}
                      disabled={actionLoading === acc.id}
                      aria-label={`Unlink ${label}`}
                      className="text-xs text-destructive hover:text-destructive hover:bg-destructive/10 p-2 cursor-pointer"
                    >
                      <Trash2 className="w-4 h-4" />
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
      </div>

      <TelegramLinkModal
        isOpen={linkModalOpen}
        onClose={() => setLinkModalOpen(false)}
        onSuccess={loadAccounts}
        defaultRole={linkRole}
      />
    </div>
  );
};
