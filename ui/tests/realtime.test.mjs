import test from 'node:test';
import assert from 'node:assert/strict';

import { buildLockerEventsUrl, subscribeLockerEvents } from '../src/utils/realtime.js';

class FakeEventSource {
  static CLOSED = 2;
  static instances = [];

  constructor(url) {
    this.url = url;
    this.readyState = 1;
    this.listeners = new Map();
    this.closed = false;
    FakeEventSource.instances.push(this);
  }

  addEventListener(name, handler) {
    const list = this.listeners.get(name) || [];
    list.push(handler);
    this.listeners.set(name, list);
  }

  emit(name, payload) {
    const evt = { data: payload == null ? undefined : JSON.stringify(payload) };
    for (const h of this.listeners.get(name) || []) {
      h(evt);
    }
  }

  close() {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }
}

test('buildLockerEventsUrl builds safe public SSE endpoint path', () => {
  assert.equal(
    buildLockerEventsUrl('', 7),
    '/api/notifications/public/lockers/7/events',
  );
  assert.equal(
    buildLockerEventsUrl('https://api.locker-drone.tech/', 42),
    'https://api.locker-drone.tech/api/notifications/public/lockers/42/events',
  );
});

test('subscribeLockerEvents delivers locker-update, suppresses initial connected, and fires on reconnect', () => {
  FakeEventSource.instances = [];
  const events = [];
  const statuses = [];

  const stop = subscribeLockerEvents('/api/notifications/public/lockers/7/events', {
    EventSourceImpl: FakeEventSource,
    onEvent: (data) => events.push(data),
    onStatusChange: (live) => statuses.push(live),
    setTimeoutImpl: (fn) => {
      fn();
      return 1;
    },
    clearTimeoutImpl: () => {},
  });

  assert.equal(FakeEventSource.instances.length, 1);
  const first = FakeEventSource.instances[0];
  first.emit('connected', { lockerId: 7, type: 'CONNECTED' });
  assert.equal(events.length, 0);
  assert.deepEqual(statuses, [true]);

  first.emit('locker-update', { lockerId: 7, type: 'ORDER_STATUS_CHANGED' });
  assert.equal(events.length, 1);
  assert.equal(events[0].type, 'ORDER_STATUS_CHANGED');

  // Connection drop + reconnect triggers sync event once connected again
  first.readyState = FakeEventSource.CLOSED;
  first.onerror?.();
  assert.equal(FakeEventSource.instances.length, 2);
  const second = FakeEventSource.instances[1];
  second.emit('connected', { lockerId: 7, type: 'CONNECTED' });
  assert.equal(events.length, 2);
  assert.equal(events[1].type, 'CONNECTED');

  stop();
  assert.equal(second.closed, true);
});
