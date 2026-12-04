import React, { useState } from 'react';
import { api } from '@/services/api';
import { useApp } from '@/context/AppContext';
import { safeCopyToClipboard } from '@/lib/clipboard';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { ShieldCheck, Lock, User, AlertCircle, Loader2, Copy } from 'lucide-react';

interface MultiTenantAuthModalProps {
  isOpen: boolean;
  onClose?: () => void;
  onSuccess: () => void;
  canClose?: boolean;
}

export const MultiTenantAuthModal: React.FC<MultiTenantAuthModalProps> = ({
  isOpen,
  onClose,
  onSuccess,
  canClose = true,
}) => {
  const { addToast } = useApp();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [deviceName, setDeviceName] = useState('Current Browser');
  const [bootstrapToken, setBootstrapToken] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [pendingDeviceApproval, setPendingDeviceApproval] = useState<boolean>(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (loading) return;
    setLoading(true);
    setError(null);

    try {
      if (mode === 'register') {
        const res = await api.v3Register({
          username,
          password,
          device_name: deviceName,
          bootstrap_token: bootstrapToken || undefined,
        });
        if (res.recovery_codes && res.recovery_codes.length > 0) {
          setRecoveryCodes(res.recovery_codes);
        } else {
          onSuccess();
          if (canClose && onClose) {
            onClose();
          }
        }
      } else {
        const res = await api.v3Login({
          username,
          password,
          device_name: deviceName,
        });
        if (!res.device_verified) {
          setPendingDeviceApproval(true);
        } else {
          onSuccess();
          if (canClose && onClose) {
            onClose();
          }
        }
      }
    } catch (err: any) {
      setError(err?.message || 'Authentication failed.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(val) => {
        if (!val && canClose && onClose) {
          onClose();
        }
      }}
    >
      <DialogContent
        showCloseButton={canClose}
        onEscapeKeyDown={(e) => {
          if (!canClose) e.preventDefault();
        }}
        onPointerDownOutside={(e) => {
          if (!canClose) e.preventDefault();
        }}
        className="sm:max-w-md bg-card border-border text-card-foreground"
      >
        <DialogHeader className="pb-4 border-b border-border">
          <div className="flex items-center gap-2.5 pr-6">
            <div className="w-8 h-8 rounded-lg bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0">
              <ShieldCheck className="w-4 h-4" />
            </div>
            <div>
              <DialogTitle className="font-semibold text-base text-foreground">
                {recoveryCodes.length > 0
                  ? 'Save Recovery Codes'
                  : pendingDeviceApproval
                  ? 'Device Approval Required'
                  : mode === 'login'
                  ? 'Sign In to TG Power Suite'
                  : 'Create Identity'}
              </DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground">
                TG Power Suite v3.0 Multi-Tenant Access
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        {/* Recovery codes display */}
        {recoveryCodes.length > 0 && (
          <div className="my-2 space-y-4">
            <div className="p-3 bg-amber-500/10 border border-amber-500/30 rounded-xl text-amber-800 dark:text-amber-300 text-xs">
              Save these recovery codes securely. They will never be shown again and can be used to recover your account.
            </div>
            <div className="grid grid-cols-2 gap-2 bg-muted/40 p-4 rounded-xl border border-border font-mono text-xs text-emerald-700 dark:text-emerald-400">
              {recoveryCodes.map((code, idx) => (
                <div key={idx} className="p-1.5 bg-background rounded text-center border border-border">
                  {code}
                </div>
              ))}
            </div>
            <Button
              className="w-full text-xs cursor-pointer"
              onClick={async () => {
                const ok = await safeCopyToClipboard(recoveryCodes.join('\n'));
                if (ok) {
                  addToast({ type: 'success', title: 'Recovery Codes Copied', message: 'Store them in a safe place.' });
                }
                onSuccess();
                if (canClose && onClose) {
                  onClose();
                }
              }}
            >
              <Copy className="w-3.5 h-3.5 mr-1.5" />
              Copy Codes &amp; Continue
            </Button>
          </div>
        )}

        {/* Untrusted Device Pending Approval */}
        {pendingDeviceApproval && recoveryCodes.length === 0 && (
          <div className="my-2 space-y-4 text-center">
            <div className="p-4 bg-purple-500/10 border border-purple-500/30 rounded-xl text-purple-800 dark:text-purple-300 text-xs text-left leading-relaxed">
              This device is not yet verified. Open an active trusted session (Account Devices) or ask an administrator to approve this device before accessing media streams.
            </div>
            <Button
              className="w-full text-xs cursor-pointer"
              onClick={() => {
                setPendingDeviceApproval(false);
                onSuccess();
                if (canClose && onClose) {
                  onClose();
                }
              }}
            >
              Continue
            </Button>
          </div>
        )}

        {/* Form Body */}
        {recoveryCodes.length === 0 && !pendingDeviceApproval && (
          <form onSubmit={handleSubmit} className="my-2 space-y-3.5">
            <div className="flex bg-muted p-1 rounded-xl">
              <button
                type="button"
                disabled={loading}
                onClick={() => {
                  setMode('login');
                  setError(null);
                }}
                className={`flex-1 py-1.5 text-xs font-medium rounded-lg transition-colors cursor-pointer ${
                  mode === 'login' ? 'bg-card text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={() => {
                  setMode('register');
                  setError(null);
                }}
                className={`flex-1 py-1.5 text-xs font-medium rounded-lg transition-colors cursor-pointer ${
                  mode === 'register' ? 'bg-card text-foreground shadow-xs' : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                Register
              </button>
            </div>

            <div className="space-y-1">
              <label htmlFor="v3-auth-username" className="text-xs text-muted-foreground">Username</label>
              <div className="relative">
                <User className="w-4 h-4 text-muted-foreground absolute left-3 top-3" />
                <input
                  id="v3-auth-username"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Username"
                  disabled={loading}
                  className="w-full bg-background border border-input rounded-xl pl-9 pr-3 py-2 text-sm text-foreground focus:outline-none focus:border-primary"
                  required
                />
              </div>
            </div>

            <div className="space-y-1">
              <label htmlFor="v3-auth-password" className="text-xs text-muted-foreground">Password</label>
              <div className="relative">
                <Lock className="w-4 h-4 text-muted-foreground absolute left-3 top-3" />
                <input
                  id="v3-auth-password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Password (min 8 characters)"
                  minLength={8}
                  disabled={loading}
                  className="w-full bg-background border border-input rounded-xl pl-9 pr-3 py-2 text-sm text-foreground focus:outline-none focus:border-primary"
                  required
                />
              </div>
            </div>

            {mode === 'register' && (
              <>
                <div className="space-y-1">
                  <label htmlFor="v3-auth-device" className="text-xs text-muted-foreground">Device Name</label>
                  <input
                    id="v3-auth-device"
                    type="text"
                    value={deviceName}
                    onChange={(e) => setDeviceName(e.target.value)}
                    placeholder="e.g. My Laptop"
                    disabled={loading}
                    className="w-full bg-background border border-input rounded-xl px-3 py-2 text-sm text-foreground focus:outline-none focus:border-primary"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="v3-auth-bootstrap" className="text-xs text-muted-foreground">Admin Bootstrap Token (Optional)</label>
                  <input
                    id="v3-auth-bootstrap"
                    type="password"
                    value={bootstrapToken}
                    onChange={(e) => setBootstrapToken(e.target.value)}
                    placeholder="Leave empty unless configuring first admin"
                    disabled={loading}
                    className="w-full bg-background border border-input rounded-xl px-3 py-2 text-sm text-foreground focus:outline-none focus:border-primary"
                  />
                </div>
              </>
            )}

            {error && (
              <div className="p-3 bg-destructive/10 border border-destructive/20 rounded-xl text-destructive text-xs flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <Button type="submit" disabled={loading} className="w-full text-xs mt-2 cursor-pointer">
              {loading && <Loader2 className="w-4 h-4 animate-spin mr-1.5" />}
              {mode === 'login' ? 'Sign In' : 'Create Identity'}
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
};
