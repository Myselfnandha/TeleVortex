import { io, Socket } from 'socket.io-client';
import type { SnifferFeedItem, TelemetryStats, TrackedEpisodeRelease, TrackedSeriesRule } from '@/types';
import { api } from './api';

type Listener<T> = (data: T) => void;

export interface SeriesEpisodeEvent {
  detection: TrackedEpisodeRelease;
  rule: TrackedSeriesRule;
  is_upgrade: boolean;
  title: string;
  message: string;
}

class SocketService {
  private socket: Socket | null = null;
  private currentToken = '';
  private unsubTokenChange: (() => void) | null = null;
  private connectionListeners = new Set<Listener<boolean>>();
  private telemetryListeners = new Set<Listener<TelemetryStats>>();
  private uploadProgressListeners = new Set<Listener<any>>();
  private queueSnapshotListeners = new Set<Listener<any[]>>();
  private snifferFeedListeners = new Set<Listener<SnifferFeedItem>>();
  private cinemaUpdateListeners = new Set<Listener<any>>();
  private dialogUpdateListeners = new Set<Listener<any>>();
  private continueWatchingListeners = new Set<Listener<any>>();
  private floodWaitListeners = new Set<Listener<{ active: boolean; seconds: number; message?: string }>>();
  private networkStatusListeners = new Set<Listener<{ online: boolean; reason?: string; ip?: string }>>();
  private seriesEpisodeListeners = new Set<Listener<SeriesEpisodeEvent>>();
  private seriesStateListeners = new Set<Listener<any>>();

  public isConnected = false;

  init(explicitToken?: string) {
    if (!this.unsubTokenChange) {
      this.unsubTokenChange = api.onTokenChange((nextToken) => {
        if (nextToken !== this.currentToken || !this.isConnected) {
          this.reconnectWithToken(nextToken);
        }
      });
    }

    const token = explicitToken !== undefined ? explicitToken.trim() : api.getStoredToken();
    if (this.socket) {
      if (token !== this.currentToken) {
        this.reconnectWithToken(token);
      }
      return;
    }

    this.currentToken = token;

    this.socket = io({
      path: '/socket.io',
      transports: ['websocket', 'polling'],
      reconnectionAttempts: 30,
      reconnectionDelay: 1000,
      reconnectionDelayMax: 5000,
      timeout: 20000,
      auth: { token, apiKey: token },
      query: token ? { token } : {},
      withCredentials: true,
    });

    this.socket.io.on('reconnect_attempt', () => {
      const latestToken = api.getStoredToken();
      if (this.socket && latestToken !== this.currentToken) {
        this.currentToken = latestToken;
        this.socket.auth = { token: latestToken, apiKey: latestToken };
        this.socket.io.opts.query = latestToken ? { token: latestToken } : {};
      }
    });

    this.socket.on('connect', () => {
      this.isConnected = true;
      this.connectionListeners.forEach((fn) => fn(true));
      this.socket?.emit('queue_get');
    });

    this.socket.on('disconnect', () => {
      this.isConnected = false;
      this.connectionListeners.forEach((fn) => fn(false));
    });

    this.socket.on('telemetry:stats', (data: TelemetryStats) => {
      this.telemetryListeners.forEach((fn) => fn(data));
    });

    this.socket.on('upload:progress', (data: any) => {
      this.uploadProgressListeners.forEach((fn) => fn(data));
    });

    this.socket.on('queue:snapshot', (tasks: any[]) => {
      this.queueSnapshotListeners.forEach((fn) => fn(tasks));
    });

    this.socket.on('sniffer:sniffer_feed', (item: SnifferFeedItem) => {
      this.snifferFeedListeners.forEach((fn) => fn(item));
    });

    this.socket.on('sniffer:feed_snapshot', (items: SnifferFeedItem[]) => {
      if (Array.isArray(items)) {
        items.forEach((item) => {
          this.snifferFeedListeners.forEach((fn) => fn(item));
        });
      }
    });

    this.socket.on('cinema:videos_updated', (data: any) => {
      this.cinemaUpdateListeners.forEach((fn) => fn(data));
    });

    this.socket.on('chats:dialog_updated', (data: any) => {
      this.dialogUpdateListeners.forEach((fn) => fn(data));
    });

    this.socket.on('media:continue_watching_updated', (data: any) => {
      this.continueWatchingListeners.forEach((fn) => fn(data));
    });

    this.socket.on('floodwait:status', (data: { active: boolean; seconds: number; message?: string }) => {
      this.floodWaitListeners.forEach((fn) => fn(data));
    });

    this.socket.on('network:status', (data: { online: boolean; reason?: string; ip?: string }) => {
      this.networkStatusListeners.forEach((fn) => fn(data));
    });

    this.socket.on('series_tracker:episode_detected', (data: SeriesEpisodeEvent) => {
      this.seriesEpisodeListeners.forEach((fn) => fn(data));
    });

    this.socket.on('series_tracker:episode_upgraded', (data: SeriesEpisodeEvent) => {
      this.seriesEpisodeListeners.forEach((fn) => fn(data));
    });

    this.socket.on('series_tracker:rules_updated', (data: any) => {
      this.seriesStateListeners.forEach((fn) => fn(data));
    });

    this.socket.on('series_tracker:scan_complete', (data: any) => {
      this.seriesStateListeners.forEach((fn) => fn(data));
    });
  }

  onConnectionChange(fn: Listener<boolean>): () => void {
    this.connectionListeners.add(fn);
    fn(this.isConnected);
    return () => this.connectionListeners.delete(fn);
  }

  onTelemetry(fn: Listener<TelemetryStats>): () => void {
    this.telemetryListeners.add(fn);
    return () => this.telemetryListeners.delete(fn);
  }

  onUploadProgress(fn: Listener<any>): () => void {
    this.uploadProgressListeners.add(fn);
    return () => this.uploadProgressListeners.delete(fn);
  }

  onQueueSnapshot(fn: Listener<any[]>): () => void {
    this.queueSnapshotListeners.add(fn);
    return () => this.queueSnapshotListeners.delete(fn);
  }

  onSnifferFeed(fn: Listener<SnifferFeedItem>): () => void {
    this.snifferFeedListeners.add(fn);
    return () => this.snifferFeedListeners.delete(fn);
  }

  onCinemaUpdate(fn: Listener<any>): () => void {
    this.cinemaUpdateListeners.add(fn);
    return () => this.cinemaUpdateListeners.delete(fn);
  }

  onDialogUpdate(fn: Listener<any>): () => void {
    this.dialogUpdateListeners.add(fn);
    return () => this.dialogUpdateListeners.delete(fn);
  }

  onContinueWatchingUpdate(fn: Listener<any>): () => void {
    this.continueWatchingListeners.add(fn);
    return () => this.continueWatchingListeners.delete(fn);
  }

  onFloodWait(fn: Listener<{ active: boolean; seconds: number; message?: string }>): () => void {
    this.floodWaitListeners.add(fn);
    return () => this.floodWaitListeners.delete(fn);
  }

  onNetworkStatus(fn: Listener<{ online: boolean; reason?: string; ip?: string }>): () => void {
    this.networkStatusListeners.add(fn);
    return () => this.networkStatusListeners.delete(fn);
  }

  onSeriesEpisode(fn: Listener<SeriesEpisodeEvent>): () => void {
    this.seriesEpisodeListeners.add(fn);
    return () => this.seriesEpisodeListeners.delete(fn);
  }

  onSeriesTrackerUpdate(fn: Listener<any>): () => void {
    this.seriesStateListeners.add(fn);
    return () => this.seriesStateListeners.delete(fn);
  }

  requestQueueSnapshot() {
    this.socket?.emit('queue_get');
  }

  refreshConnection() {
    this.reconnectWithToken(api.getStoredToken());
  }

  reconnectWithToken(token?: string) {
    if (this.socket) {
      try {
        this.socket.disconnect();
      } catch (err) {
        console.debug('Socket disconnect notice:', err);
      }
      this.socket = null;
      this.isConnected = false;
    }
    this.init(token);
  }
}

export const socketService = new SocketService();
