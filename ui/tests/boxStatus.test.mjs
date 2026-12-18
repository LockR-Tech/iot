import test from 'node:test';
import assert from 'node:assert/strict';
import {
  countFreeRentableBoxes,
  mergeBoxesWithLayout,
  reportBoxStatus,
  resolveBoxVisualState,
  resolveEffectiveStatus,
} from '../src/utils/boxStatus.js';

test('drone cell OUT_OF_SERVICE renders out-of-service instead of drone', () => {
  const box = { boxId: 2, boxNumber: 2, cellType: 'DRONE', status: 'OUT_OF_SERVICE' };
  const visual = resolveBoxVisualState(box, null);
  assert.equal(visual.boxClass, 'out-of-service');
  assert.equal(visual.statusKey, 'boxes.status.outOfService');
  assert.equal(visual.isAvail, false);
});

test('drone cell RESERVED / OCCUPIED / FAULT / PENDING_CHECK / CLEANING never masquerades as available drone', () => {
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'RESERVED' }, null).statusKey,
    'boxes.status.booked',
  );
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'OCCUPIED' }, null).statusKey,
    'boxes.status.inUse',
  );
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'FAULT' }, null).statusKey,
    'boxes.status.fault',
  );
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'PENDING_CHECK' }, null).statusKey,
    'boxes.status.pendingCheck',
  );
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'CLEANING' }, null).statusKey,
    'boxes.status.cleaning',
  );
  assert.equal(
    resolveBoxVisualState({ boxId: 3, cellType: 'DRONE', status: 'AVAILABLE' }, null).statusKey,
    'boxes.status.drone',
  );
});

test('PENDING_CHECK box never hides behind "yours"; owner can still open if order matches', () => {
  const box = { boxId: 6, boxNumber: 6, cellType: 'STANDARD', status: 'PENDING_CHECK' };
  const order = { id: 101, sendBoxId: 6, status: 'STORING', pinCode: '123456' };

  const visual = resolveBoxVisualState(box, order);
  assert.equal(visual.statusKey, 'boxes.status.pendingCheck');
  assert.equal(visual.boxClass, 'pending-check yours-ring');
  assert.equal(visual.canManage, true);

  // FAULT blocks owner manage and shows fault status
  const faultVisual = resolveBoxVisualState({ ...box, status: 'FAULT' }, order);
  assert.equal(faultVisual.statusKey, 'boxes.status.fault');
  assert.equal(faultVisual.canManage, false);
});

test('AVAILABLE box with stale INITIALIZED order is free, while active STORING/overdue order is never rentable', () => {
  const box = { boxId: 5, boxNumber: 5, cellType: 'STANDARD', status: 'AVAILABLE' };
  const staleInitOrder = { id: 99, sendBoxId: 5, status: 'INITIALIZED', isPaid: true, pinCode: '654321' };
  const activeStoringOrder = { id: 100, sendBoxId: 5, status: 'STORING', isPaid: false, pinCode: '112233' };

  const initVisual = resolveBoxVisualState(box, staleInitOrder);
  assert.equal(initVisual.boxClass, 'available');
  assert.equal(initVisual.statusKey, 'boxes.status.free');
  assert.equal(initVisual.isAvail, true);
  assert.equal(initVisual.canManage, false);

  const storingVisual = resolveBoxVisualState(box, activeStoringOrder);
  assert.equal(storingVisual.boxClass, 'yours');
  assert.equal(storingVisual.statusKey, 'boxes.status.yours');
  assert.equal(storingVisual.isAvail, false);
  assert.equal(storingVisual.canManage, true);
});

test('mergeBoxesWithLayout normalizes inactive AVAILABLE boxes to OUT_OF_SERVICE and handles missing /boxes', () => {
  const merged = mergeBoxesWithLayout(
    [{ id: 2, boxNumber: 2, status: 'AVAILABLE' }],
    [{ id: 2, boxNumber: 2, status: 'AVAILABLE', active: false, cellType: 'DRONE', rowIndex: 1, colIndex: 2, doorOpen: false }],
  );
  assert.equal(merged[0].status, 'OUT_OF_SERVICE');
  assert.equal(resolveEffectiveStatus({ status: 'AVAILABLE', active: false }), 'OUT_OF_SERVICE');

  const fromLayoutOnly = mergeBoxesWithLayout([], [
    { id: 1, boxNumber: 1, status: 'AVAILABLE', cellType: 'XL', doorOpen: false },
    { id: 3, boxNumber: 3, status: 'AVAILABLE', cellType: 'DRONE', doorOpen: false },
  ]);
  assert.equal(fromLayoutOnly.length, 2);
  assert.equal(countFreeRentableBoxes(fromLayoutOnly), 1);
});

test('reportBoxStatus checks inUse/booked/outOfService/cleaning before drone', () => {
  assert.equal(reportBoxStatus({ cellType: 'DRONE', status: 'OCCUPIED' }).key, 'report.status.inUse');
  assert.equal(reportBoxStatus({ cellType: 'DRONE', status: 'RESERVED' }).key, 'report.status.booked');
  assert.equal(reportBoxStatus({ cellType: 'DRONE', status: 'OUT_OF_SERVICE' }).blocked, true);
  assert.equal(reportBoxStatus({ cellType: 'STANDARD', status: 'CLEANING' }).key, 'boxes.status.cleaning');
});
