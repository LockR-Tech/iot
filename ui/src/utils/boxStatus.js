// Trạng thái & phân loại ô tủ dùng chung cho các màn hình kiosk (chọn ô, báo hư, đếm ô trống),
// đồng bộ thứ tự ưu tiên với backend (LockerService.displayStatus) và app mobile (LockerLayoutHelper).

export const REPORT_MAINTENANCE_STATUSES = ['OUT_OF_SERVICE', 'MAINTENANCE', 'OFFLINE', 'CLEANING'];

const IN_USE_STATUSES = new Set(['RENTED', 'OCCUPIED', 'STORING', 'IN_USE']);
const BOOKED_STATUSES = new Set(['BOOKED', 'RESERVED']);
const MAINTENANCE_STATUSES = new Set(['MAINTENANCE', 'OFFLINE']);
// Chỉ các trạng thái ô thực sự đang giữ chỗ / chứa đồ / chờ kiểm tra mới được coi là "Ô của bạn".
// Ô đã về AVAILABLE (nhả giữ chỗ / KTV giải phóng) hoặc OUT_OF_SERVICE / CLEANING / FAULT không bao giờ
// bị đơn cũ đè lên thành "Ô của bạn".
const ORDER_HELD_OR_PENDING_STATUSES = new Set([
  'RESERVED',
  'BOOKED',
  'OCCUPIED',
  'RENTED',
  'IN_USE',
  'STORING',
  'PENDING_CHECK',
]);

export function isDroneCell(box) {
  return String(box?.cellType || box?.type || '').toUpperCase() === 'DRONE';
}

export function resolveEffectiveStatus(box) {
  const raw = String(box?.status || '').toUpperCase();
  if (box?.active === false && raw === 'AVAILABLE') {
    return 'OUT_OF_SERVICE';
  }
  return raw;
}

export function isManageableOrderBoxStatus(effectiveStatus) {
  return ORDER_HELD_OR_PENDING_STATUSES.has(String(effectiveStatus || '').toUpperCase());
}

/** Hợp nhất danh sách `/boxes` với `/layout` (ưu tiên `layout/cells` vì có active, cellType, toạ độ, cảm biến cửa). */
export function mergeBoxesWithLayout(boxesData, layoutCells) {
  const hasBoxes = Array.isArray(boxesData) && boxesData.length > 0;
  const hasCells = Array.isArray(layoutCells) && layoutCells.length > 0;
  if (!hasBoxes && !hasCells) return [];
  if (!hasBoxes) {
    return layoutCells.map(cell => {
      const box = {
        ...cell,
        boxId: cell.id ?? cell.boxId,
        type: cell.cellType ?? cell.type,
        doorOpen: cell.doorOpen === true,
      };
      return { ...box, status: resolveEffectiveStatus(box) };
    });
  }
  const byNumber = new Map();
  const byId = new Map();
  if (hasCells) {
    for (const c of layoutCells) {
      if (c.boxNumber != null) byNumber.set(c.boxNumber, c);
      if (c.id != null) byId.set(c.id, c);
    }
  }
  return boxesData.map(b => {
    const id = b.boxId ?? b.id;
    const cell = (id != null && byId.get(id)) || (b.boxNumber != null ? byNumber.get(b.boxNumber) : null);
    const merged = {
      ...b,
      boxId: id,
      status: cell?.status ?? b.status,
      active: cell?.active ?? b.active,
      faultReason: cell?.faultReason ?? b.faultReason,
      preFaultStatus: cell?.preFaultStatus ?? b.preFaultStatus,
      cellType: cell?.cellType ?? b.cellType,
      type: cell?.cellType ?? b.cellType ?? b.type,
      rowIndex: cell?.rowIndex ?? b.rowIndex,
      colIndex: cell?.colIndex ?? b.colIndex,
      doorOpen: cell ? cell.doorOpen === true : b.doorOpen === true,
    };
    return { ...merged, status: resolveEffectiveStatus(merged) };
  });
}

/** Đếm số ô trống khách có thể chọn thuê tại kiosk: AVAILABLE, đang hoạt động, cửa đóng, không phải ô drone. */
export function countFreeRentableBoxes(cells) {
  if (!Array.isArray(cells) || cells.length === 0) return null;
  return cells.filter(c =>
    resolveEffectiveStatus(c) === 'AVAILABLE'
    && c?.doorOpen !== true
    && !isDroneCell(c)
  ).length;
}

/**
 * Xác định trạng thái hiển thị & quyền tương tác của một ô trên màn hình chọn ô Kiosk.
 * Trạng thái vật lý/vận hành của ô (FAULT, PENDING_CHECK, OUT_OF_SERVICE, MAINTENANCE, CLEANING,
 * RESERVED/OCCUPIED) luôn được kiểm tra trước — KHÔNG để `isDrone` hay `myOrder` che khuất.
 */
export function resolveBoxVisualState(box, myOrder) {
  const effectiveStatus = resolveEffectiveStatus(box);
  const isDrone = isDroneCell(box);
  const orderStatus = String(myOrder?.status || '').toUpperCase();
  // Nếu đơn đang chứa đồ/quá hạn (STORING/RETURNED), KHÔNG BAO GIỜ cho phép ô hiển thị "Trống" để thuê mới
  // ngay cả khi trạng thái ô từng bị lệch tạm thời về AVAILABLE.
  const orderInBoxLocked = myOrder && ['STORING', 'RETURNED'].includes(orderStatus) && effectiveStatus === 'AVAILABLE';
  const activeOwnerOrder = myOrder && (isManageableOrderBoxStatus(effectiveStatus) || orderInBoxLocked) ? myOrder : null;

  if (effectiveStatus === 'FAULT') {
    return {
      effectiveStatus,
      boxClass: 'fault',
      statusKey: 'boxes.status.fault',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (effectiveStatus === 'PENDING_CHECK') {
    // Ô chờ KTV kiểm tra: luôn hiển thị đúng "Chờ KTV kiểm tra" (không giấu dưới "Ô của bạn");
    // nếu khách là chủ đơn đang nằm trong ô này vẫn cho phép chạm để mở theo quy tắc backend.
    return {
      effectiveStatus,
      boxClass: activeOwnerOrder ? 'pending-check yours-ring' : 'pending-check',
      statusKey: 'boxes.status.pendingCheck',
      isAvail: false,
      canManage: Boolean(activeOwnerOrder),
      ownerOrder: activeOwnerOrder,
    };
  }
  if (effectiveStatus === 'OUT_OF_SERVICE') {
    return {
      effectiveStatus,
      boxClass: 'out-of-service',
      statusKey: 'boxes.status.outOfService',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (MAINTENANCE_STATUSES.has(effectiveStatus)) {
    return {
      effectiveStatus,
      boxClass: 'offline',
      statusKey: 'boxes.status.maintenance',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (effectiveStatus === 'CLEANING') {
    return {
      effectiveStatus,
      boxClass: 'cleaning',
      statusKey: 'boxes.status.cleaning',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (activeOwnerOrder) {
    return {
      effectiveStatus,
      boxClass: 'yours',
      statusKey: 'boxes.status.yours',
      isAvail: false,
      canManage: true,
      ownerOrder: activeOwnerOrder,
    };
  }
  if (IN_USE_STATUSES.has(effectiveStatus)) {
    return {
      effectiveStatus,
      boxClass: 'rented',
      statusKey: 'boxes.status.inUse',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (BOOKED_STATUSES.has(effectiveStatus)) {
    return {
      effectiveStatus,
      boxClass: 'booked',
      statusKey: 'boxes.status.booked',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (effectiveStatus === 'AVAILABLE' && box?.doorOpen === true) {
    return {
      effectiveStatus,
      boxClass: 'door-open',
      statusKey: 'boxes.status.doorOpen',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (effectiveStatus === 'AVAILABLE' && isDrone) {
    return {
      effectiveStatus,
      boxClass: 'drone',
      statusKey: 'boxes.status.drone',
      isAvail: false,
      canManage: false,
      ownerOrder: null,
    };
  }
  if (effectiveStatus === 'AVAILABLE') {
    return {
      effectiveStatus,
      boxClass: 'available',
      statusKey: 'boxes.status.free',
      isAvail: true,
      canManage: false,
      ownerOrder: null,
    };
  }
  return {
    effectiveStatus,
    boxClass: 'offline',
    statusKey: 'boxes.status.unusable',
    isAvail: false,
    canManage: false,
    ownerOrder: null,
  };
}

/** Trạng thái hiển thị ở màn báo sự cố kiosk (`blocked` = không chọn được). */
export function reportBoxStatus(box) {
  const status = resolveEffectiveStatus(box);
  const isDrone = isDroneCell(box);
  if (status === 'FAULT' || status === 'PENDING_CHECK') {
    return { key: 'report.status.reported', cls: 'reported' };
  }
  if (status === 'OUT_OF_SERVICE') {
    return { key: 'boxes.status.outOfService', cls: 'out-of-service', blocked: true };
  }
  if (MAINTENANCE_STATUSES.has(status)) {
    return { key: 'report.status.maintenance', cls: 'offline', blocked: true };
  }
  if (status === 'CLEANING') {
    return { key: 'boxes.status.cleaning', cls: 'cleaning', blocked: true };
  }
  if (IN_USE_STATUSES.has(status)) return { key: 'report.status.inUse' };
  if (BOOKED_STATUSES.has(status)) return { key: 'report.status.booked' };
  if (status === 'AVAILABLE' && box?.doorOpen === true) return { key: 'boxes.status.doorOpen' };
  if (status === 'AVAILABLE' && isDrone) return { key: 'report.status.drone' };
  if (status === 'AVAILABLE') return { key: 'report.status.free' };
  return { key: 'report.status.tap' };
}
