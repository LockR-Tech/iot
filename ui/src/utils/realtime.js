/**
 * Helpers for Kiosk realtime Server-Sent Events (SSE) synchronization.
 */

export function buildLockerEventsUrl(baseUrl, lockerId) {
  const base = (baseUrl || '').replace(/\/+$/, '');
  return `${base}/api/notifications/public/lockers/${encodeURIComponent(lockerId)}/events`;
}

export function subscribeLockerEvents(
  url,
  {
    onEvent,
    onStatusChange,
    EventSourceImpl,
    reconnectDelayMs = 5000,
    setTimeoutImpl = setTimeout,
    clearTimeoutImpl = clearTimeout,
  } = {},
) {
  const Ctor = EventSourceImpl ?? (typeof EventSource !== 'undefined' ? EventSource : null);
  if (!Ctor || !url) {
    onStatusChange?.(false);
    return () => {};
  }

  let closed = false;
  let hasOpenedOnce = false;
  let es = null;
  let reconnectTimer = null;

  const parseData = (raw) => {
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch {
      return { raw };
    }
  };

  const cleanupEs = () => {
    if (!es) return;
    try {
      es.close();
    } catch {
      // ignore close errors
    }
    es = null;
  };

  const scheduleReconnect = () => {
    if (closed || reconnectTimer != null) return;
    reconnectTimer = setTimeoutImpl(() => {
      reconnectTimer = null;
      if (!closed) connect();
    }, reconnectDelayMs);
  };

  const connect = () => {
    if (closed) return;
    cleanupEs();
    const current = new Ctor(url);
    es = current;

    const handleConnected = (evt) => {
      if (closed || es !== current) return;
      onStatusChange?.(true);
      const isReconnect = hasOpenedOnce;
      hasOpenedOnce = true;
      if (isReconnect) {
        onEvent?.(parseData(evt?.data) || { type: 'RECONNECTED' });
      }
    };

    const handleLockerUpdate = (evt) => {
      if (closed || es !== current) return;
      onStatusChange?.(true);
      onEvent?.(parseData(evt?.data) || { type: 'LOCKER_UPDATED' });
    };

    if (typeof current.addEventListener === 'function') {
      current.addEventListener('connected', handleConnected);
      current.addEventListener('locker-update', handleLockerUpdate);
    }

    current.onopen = () => {
      if (closed || es !== current) return;
      onStatusChange?.(true);
    };

    current.onmessage = (evt) => {
      if (closed || es !== current) return;
      onStatusChange?.(true);
      onEvent?.(parseData(evt?.data) || { type: 'MESSAGE' });
    };

    current.onerror = () => {
      if (closed || es !== current) return;
      onStatusChange?.(false);
      // Native EventSource retries automatically unless state === CLOSED (2).
      const closedState = typeof Ctor.CLOSED === 'number' ? Ctor.CLOSED : 2;
      if (current.readyState === closedState) {
        cleanupEs();
        scheduleReconnect();
      }
    };
  };

  connect();

  return () => {
    closed = true;
    if (reconnectTimer != null) {
      clearTimeoutImpl(reconnectTimer);
      reconnectTimer = null;
    }
    cleanupEs();
  };
}
