// Dựng bản build kiosk (iot/ui) cho trạm thử trên VM: phục vụ ở /thu-kiosk/kiosk/, gọi API cùng tên miền (/api/...).
// Dùng: node dung-kiosk.mjs <thư mục ui đã npm install> <thư mục ra> [base, mặc định /thu-kiosk/kiosk/]
// Gọi API của Vite thay cho dòng lệnh để đường dẫn bắt đầu bằng "/" không bị Git Bash đổi thành đường dẫn Windows.
import { existsSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [ui, ra] = process.argv.slice(2, 4).map((p) => p && path.resolve(p));
const base = process.argv[4] || '/thu-kiosk/kiosk/';
if (!ui || !ra) {
  console.error('Dùng: node dung-kiosk.mjs <thư mục ui> <thư mục ra>');
  process.exit(2);
}
const vite = path.join(ui, 'node_modules', 'vite', 'dist', 'node', 'index.js');
if (!existsSync(vite)) {
  console.error(`Chưa có Vite trong ${ui} — chạy npm install ở đó trước.`);
  process.exit(1);
}
// Biến môi trường có sẵn được Vite ưu tiên hơn file .env*: kiosk gọi /api/... cùng tên miền (Nginx chuyển tới
// backend), không có API cục bộ của Pi (đường dẫn không tồn tại ⇒ kiosk bỏ qua, không hiện màn ghép tủ).
process.env.VITE_API_URL = '';
process.env.VITE_LOCAL_API_URL = base.replace(/kiosk\/$/, 'khong-co-pi');
process.env.VITE_LOCKER_SELECTABLE = 'false';

const { build } = await import(pathToFileURL(vite).href);
await build({
  root: ui,
  mode: 'kiosk-thu',
  base,
  logLevel: 'warn',
  build: { outDir: ra, emptyOutDir: true },
});
if (!existsSync(path.join(ra, 'index.html'))) {
  console.error('Build xong mà không có index.html');
  process.exit(1);
}
console.log(`Kiosk: ${ra}`);
