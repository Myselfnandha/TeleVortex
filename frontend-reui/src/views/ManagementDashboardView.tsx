import React, { useState } from 'react';
import { useApp } from '@/context/AppContext';
import { readStorage, writeStorage } from '@/lib/clipboard';
import { UploaderView } from './UploaderView';
import { SnifferView } from './SnifferView';
import { HistoryView } from './HistoryView';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Clock,
  Columns,
  LayoutDashboard,
  Radio,
  Upload,
  X,
} from 'lucide-react';

interface ManagementDashboardViewProps {
  initialSubTab?: 'all' | 'uploader' | 'sniffer' | 'history';
}

export const ManagementDashboardView: React.FC<ManagementDashboardViewProps> = ({
  initialSubTab = 'all',
}) => {
  const { uploadQueue } = useApp();
  const [activeDeck, setActiveDeck] = useState<'all' | 'uploader' | 'sniffer' | 'history'>(initialSubTab);
  const [isHistoryDockOpen, setHistoryDockOpen] = useState<boolean>(() => {
    return readStorage('mgmt_history_dock_open', 'true') !== 'false';
  });
  const [isSnifferDockOpen, setSnifferDockOpen] = useState<boolean>(() => {
    return readStorage('mgmt_sniffer_dock_open', 'true') !== 'false';
  });

  const toggleHistoryDock = () => {
    setHistoryDockOpen((prev) => {
      const next = !prev;
      writeStorage('mgmt_history_dock_open', String(next));
      return next;
    });
  };

  const toggleSnifferDock = () => {
    setSnifferDockOpen((prev) => {
      const next = !prev;
      writeStorage('mgmt_sniffer_dock_open', String(next));
      return next;
    });
  };

  const activeUploadsCount = uploadQueue.filter(
    (t) => t.status === 'uploading' || t.status === 'streaming' || t.status === 'queued'
  ).length;

  return (
    <div className="w-full h-full p-2 sm:p-2.5 flex flex-col gap-2 min-h-0 overflow-y-auto lg:overflow-hidden animate-in fade-in duration-300">
      <div className="shrink-0 p-2 sm:p-2.5 rounded-xl border border-border/60 bg-card/75 backdrop-blur-md shadow-xs flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-tr from-sky-500/20 to-emerald-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-600 dark:text-emerald-400 shrink-0">
            <LayoutDashboard className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-semibold text-foreground">Management Dashboard</span>
              <Badge variant="outline" className="text-[10px] bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 h-4 px-1.5 py-0 shrink-0">
                Operations
              </Badge>
            </div>
            <p className="text-[11px] text-muted-foreground leading-snug">
              History on left dock • Uploader in center • Sniffer &amp; FDM on right dock
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap shrink-0 w-full sm:w-auto sm:ml-auto justify-between sm:justify-end">
          {activeDeck === 'all' && (
            <div className="flex items-center gap-1.5 flex-wrap">
              <Button
                variant={isHistoryDockOpen ? 'secondary' : 'outline'}
                size="sm"
                onClick={toggleHistoryDock}
                aria-pressed={isHistoryDockOpen}
                className="h-7 px-2.5 text-xs gap-1.5 cursor-pointer"
              >
                <Clock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" />
                <span>History {isHistoryDockOpen ? '(Docked)' : ''}</span>
              </Button>
              <Button
                variant={isSnifferDockOpen ? 'secondary' : 'outline'}
                size="sm"
                onClick={toggleSnifferDock}
                aria-pressed={isSnifferDockOpen}
                className="h-7 px-2.5 text-xs gap-1.5 cursor-pointer"
              >
                <Radio className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />
                <span>Sniffer {isSnifferDockOpen ? '(Docked)' : ''}</span>
              </Button>
            </div>
          )}

          <div className="flex items-center gap-1 p-0.5 rounded-lg bg-muted/40 border border-border/60">
            <Button
              size="sm"
              variant={activeDeck === 'all' ? 'default' : 'ghost'}
              onClick={() => setActiveDeck('all')}
              className={`h-6.5 px-2.5 text-xs gap-1 cursor-pointer ${
                activeDeck === 'all'
                  ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <Columns className="w-3 h-3" />
              <span>Docks</span>
            </Button>

            <Button
              size="sm"
              variant={activeDeck === 'uploader' ? 'default' : 'ghost'}
              onClick={() => setActiveDeck('uploader')}
              className={`h-6.5 px-2.5 text-xs gap-1 cursor-pointer ${
                activeDeck === 'uploader'
                  ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <Upload className="w-3 h-3" />
              <span>Uploader</span>
              {activeUploadsCount > 0 && (
                <span className="w-3.5 h-3.5 rounded-full bg-primary-foreground/20 text-[8px] font-bold flex items-center justify-center">
                  {activeUploadsCount}
                </span>
              )}
            </Button>

            <Button
              size="sm"
              variant={activeDeck === 'sniffer' ? 'default' : 'ghost'}
              onClick={() => setActiveDeck('sniffer')}
              className={`h-6.5 px-2.5 text-xs gap-1 cursor-pointer ${
                activeDeck === 'sniffer'
                  ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <Radio className="w-3 h-3" />
              <span>Sniffer</span>
            </Button>

            <Button
              size="sm"
              variant={activeDeck === 'history' ? 'default' : 'ghost'}
              onClick={() => setActiveDeck('history')}
              className={`h-6.5 px-2.5 text-xs gap-1 cursor-pointer ${
                activeDeck === 'history'
                  ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <Clock className="w-3 h-3" />
              <span>History</span>
            </Button>
          </div>
        </div>
      </div>

      {activeDeck === 'all' && (
        <div className="lg:flex-1 lg:min-h-0 flex flex-col lg:flex-row items-stretch gap-2.5 w-full lg:overflow-hidden">
          {isHistoryDockOpen && (
            <div className="w-full lg:w-64 xl:w-72 2xl:w-80 shrink-0 min-h-[260px] max-h-[340px] lg:max-h-none lg:min-h-0 lg:h-full flex flex-col rounded-xl border border-border/70 bg-card/65 backdrop-blur-md overflow-hidden shadow-xs animate-in slide-in-from-left duration-200">
              <div className="px-3 py-1.5 border-b border-border/40 flex items-center justify-between shrink-0 bg-muted/20">
                <div className="flex items-center gap-1.5 min-w-0">
                  <Clock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                  <span className="text-xs font-bold uppercase tracking-wider text-muted-foreground truncate">
                    History Dock
                  </span>
                </div>
                <button
                  type="button"
                  onClick={toggleHistoryDock}
                  className="text-muted-foreground hover:text-foreground p-1 rounded-md transition-colors cursor-pointer"
                  title="Close History Dock"
                  aria-label="Close History Dock"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-1">
                <HistoryView isDocked />
              </div>
            </div>
          )}

          <div className="flex-1 min-w-0 min-h-0 lg:h-full flex flex-col rounded-xl border border-border/70 bg-card/65 backdrop-blur-md overflow-hidden shadow-xs shrink-0 lg:shrink">
            <div className="px-3 py-1.5 border-b border-border/40 flex items-center justify-between shrink-0 bg-muted/20">
              <div className="flex items-center gap-1.5 min-w-0">
                <Upload className="w-3.5 h-3.5 text-sky-600 dark:text-sky-400 shrink-0" />
                <span className="text-xs font-bold uppercase tracking-wider text-muted-foreground truncate">
                  Turbo Uploader
                </span>
                {activeUploadsCount > 0 && (
                  <Badge variant="outline" className="text-[10px] bg-sky-500/15 text-sky-700 dark:text-sky-400 border-sky-500/30 h-4 px-1 py-0">
                    {activeUploadsCount} Active
                  </Badge>
                )}
              </div>
            </div>
            <div className="lg:flex-1 lg:min-h-0 lg:overflow-y-auto scrollbar-thin p-1">
              <UploaderView isDocked />
            </div>
          </div>

          {isSnifferDockOpen && (
            <div className="w-full lg:w-72 xl:w-80 2xl:w-96 shrink-0 min-h-[280px] max-h-[460px] lg:max-h-none lg:min-h-0 lg:h-full flex flex-col rounded-xl border border-border/70 bg-card/65 backdrop-blur-md overflow-hidden shadow-xs animate-in slide-in-from-right duration-200">
              <div className="px-3 py-1.5 border-b border-border/40 flex items-center justify-between shrink-0 bg-muted/20">
                <div className="flex items-center gap-1.5 min-w-0">
                  <Radio className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
                  <span className="text-xs font-bold uppercase tracking-wider text-muted-foreground truncate">
                    Sniffer &amp; FDM Dock
                  </span>
                  <Badge variant="outline" className="text-[10px] bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 border-emerald-500/30 h-4 px-1 py-0">
                    Live
                  </Badge>
                </div>
                <button
                  type="button"
                  onClick={toggleSnifferDock}
                  className="text-muted-foreground hover:text-foreground p-1 rounded-md transition-colors cursor-pointer"
                  title="Close Sniffer Dock"
                  aria-label="Close Sniffer Dock"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-1">
                <SnifferView isDocked />
              </div>
            </div>
          )}
        </div>
      )}

      {activeDeck === 'uploader' && (
        <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-border/70 bg-card/65 backdrop-blur-md p-2 shadow-xs">
          <UploaderView />
        </div>
      )}

      {activeDeck === 'sniffer' && (
        <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-border/70 bg-card/65 backdrop-blur-md p-2 shadow-xs">
          <SnifferView />
        </div>
      )}

      {activeDeck === 'history' && (
        <div className="flex-1 min-h-0 overflow-y-auto rounded-xl border border-border/70 bg-card/65 backdrop-blur-md p-2 shadow-xs">
          <HistoryView />
        </div>
      )}
    </div>
  );
};
