# Tự chạy thử TeachOnce

Hướng dẫn này để tự cài, tự bấm và tự kiểm từng phần trên máy của bạn. Mỗi phần
ghi rõ **nên thấy gì**; nếu thấy khác, đó là lỗi cần báo.

Cần có: Node 20+ và Google Chrome.

---

## 0. Lấy code, cài và bật server

Lần đầu (máy chưa có repo):

```bash
git clone https://gitlab.com/Nauq2001/teachonce.git
cd teachonce
git checkout feature/frontend-ui
```

Đã có repo thì chỉ cần kéo bản mới:

```bash
git fetch origin
git checkout feature/frontend-ui
git pull origin feature/frontend-ui
```

Rồi ở thư mục gốc `teachonce`:

```bash
npm install
npm run build:extension
```

Mở **terminal thứ hai** và để nó chạy suốt:

```bash
npm run dev:dashboard
```

Nên thấy: dòng `Local: http://localhost:5173/`.

---

## 1. Cài extension vào Chrome

1. Mở `chrome://extensions`.
2. Bật **Developer mode** (góc trên bên phải).
3. Bấm **Load unpacked**, chọn thư mục `teachonce/packages/extension/dist`.
4. Ghim icon **TeachOnce Recorder** lên thanh công cụ.

Nên thấy: extension hiện trong danh sách, không có nút **Errors** màu đỏ.

> Sau mỗi lần sửa mã extension: chạy lại `npm run build:extension`, rồi bấm nút
> tải lại (↻) của extension trong `chrome://extensions`, rồi **tải lại tab** muốn ghi.

---

## 2. Ghi một thao tác (extension)

1. Mở một trang web bình thường, ví dụ `https://example.com`.
2. Nên thấy: toolbar nhỏ ở giữa trên cùng (`00:00`, Phase Cut, Capture mờ, nút
   **Start**), và dòng "Recording only this Chrome tab…" ở góc dưới trái. Nếu cửa
   sổ rộng hơn ~1130px còn có thẻ **Ready to teach** ở góc phải.
3. Bấm icon extension để mở **side panel**. Gõ tên, ví dụ "Add a new team member".
4. Bấm **Start** trên toolbar (hoặc **Start recording** trong panel).
   - Nên thấy: màn đếm ngược toàn trang **3 → 2 → 1**, rồi toolbar rộng ra, có
     **REC** đỏ và đồng hồ chạy.
   - Thử: bấm **Esc** giữa lúc đếm ngược → huỷ, không ghi.
5. Thao tác trên trang, rồi bấm **Phase Cut**.
   - Nên thấy: nút đổi thành "Phase cut" màu xanh khoảng 1 giây, toolbar **không
     xô lệch**. Side panel thêm một phase.
6. Bấm **Capture**.
   - Nên thấy: "Captured" xanh khoảng 1 giây; phase hiện "1 image".
   - Nếu thấy **"Tab not in front"**: tab đang ghi không ở phía trước hoặc cửa sổ
     không được focus. Bấm vào trang rồi thử lại — đây là cố ý, không chụp nhầm tab.
7. Trong panel, bấm **Re-record** trên một phase → đếm ngược hiện ra trên trang.
   Bấm **Esc** để huỷ.
8. Bấm **Stop recording** trong panel (hoặc **Stop** trên toolbar).

## 2b. Di chuyển toolbar và hiệu ứng

| Thử | Nên thấy |
|---|---|
| Rê chuột lên toolbar | Một thanh nhỏ xám hiện ở mép trên toolbar (tay nắm) |
| Kéo tay nắm, nền toolbar, đồng hồ hoặc nút đang mờ | Toolbar nhấc lên, bóng đậm hơn, **hơi nghiêng** theo hướng kéo nhanh, thẳng lại khi dừng tay |
| Trong lúc kéo | Một **khung nét đứt** hiện ở giữa phía trên — chỗ nhà của toolbar |
| Kéo lại gần khung đó | Khung chuyển **nét liền** và phồng nhẹ; thả tay → toolbar nảy về giữa |
| Kéo ra mép màn hình | Không ra khỏi màn hình, luôn cách mép 8px |
| Thả ở chỗ khác rồi tải lại trang | Toolbar vẫn ở chỗ đó (nhớ riêng cho từng trang web) |
| Bấm đúp tay nắm, hoặc Tab tới tay nắm rồi nhấn **Home** | Toolbar nảy về giữa phía trên |
| Tab tới tay nắm, nhấn mũi tên (giữ Shift) | Dịch 16px (64px) |
| Bấm **Start** | Đếm ngược có **vòng trắng chạy hết** sau mỗi số |
| Khi đang ghi | Chấm đỏ REC **toả sóng**; viền toolbar đỏ nhạt thở chậm |
| Rê chuột lên **Stop** | Viền đỏ mảnh và bóng đỏ nhẹ, nút **không** đỏ đặc |
| Bấm **Capture** | Trang **loé trắng** rất nhanh như chụp ảnh; nút "Captured" có gợn xanh toả ra |
| Bấm **Phase Cut** | Nút "Phase cut" có gợn xanh toả ra, toolbar không xô lệch |

Ảnh chụp **không** được có toolbar hay vệt trắng: xem ở thẻ phase trong side panel.

Kiểm chế độ giảm chuyển động: macOS **System Settings → Accessibility → Display →
Reduce motion** bật lên, tải lại tab. Nên thấy: không nghiêng, không loé, không gợn,
chấm REC đứng yên, vòng đếm ngược đứng yên đầy đủ; toolbar vẫn kéo được.

## 3. Xem lại và gửi (side panel)

1. Nên thấy: "Review your phases", chip số xám, nút **Done — Send** mờ, và dòng
   "Review needed · 1 of N" + "Open each phase to check it…".
2. Bấm vào **từng thẻ phase**. Chip chuyển xanh.
3. Khi tất cả đã xem: "Everything is ready to send", nút gửi sáng lên.
4. Thử **Edit** để đổi tên một phase (Enter để lưu, Esc để huỷ).
5. Bấm **Done — Send N phases**.
   - Nên thấy: một file `teachonce-session-….json` được tải về, và một tab
     dashboard mở ra ở `/library?handoff=…`.
   - **Lưu ý:** dashboard hiện **chưa hiển thị** phiên vừa gửi. Chưa có màn nào
     trong Figma nhận nó. Tab mở ra là đúng; không thấy phiên là giới hạn đã biết.

---

## 4. Workflow Library (dashboard)

Mở `http://localhost:5173/library`.

| Thử | Nên thấy |
|---|---|
| Bấm hàng "Update the daily Excel report" | Pane phải đổi sang workflow đó, pill **Stopped**, nút cuối là **Run**, "Run now" mờ |
| Timeline của workflow đó (5 phase) | Lane cuộn ngang, có nút **›** ở góc phải |
| Gõ `quarterly finance` vào ô tìm | "0 results", pane phải "No workflow selected" + **Clear search** |
| Bấm ô **Trigger / Daily · 09:00** | Popover "Schedule workflow"; **Esc** hoặc bấm ra ngoài để đóng |
| Bấm **•••** ở góc phải tiêu đề | Menu 4 mục, Delete màu đỏ; **Esc** để đóng |
| Bấm **New workflow**, điền tên + mục tiêu, bấm **Start creating workflow** | Có extension: "Ready to teach". Không có: "TeachOnce Recorder isn't on" |
| Bấm **Test with sample data** | Test Lab mở trong **tab mới** |

Các trạng thái cần dữ liệu chưa có — mở bằng đường dẫn:

- `http://localhost:5173/library?state=empty` — thư viện trống
- `http://localhost:5173/library?state=loading` — đang tải
- `http://localhost:5173/library?state=failed` — lần chạy lỗi (banner đỏ, nút **Retry**)

Thử thu nhỏ cửa sổ dưới ~1280px: pane phải biến thành **drawer**; bấm một hàng để
mở, bấm **‹** hoặc **Esc** để đóng.

---

## 5. Test Lab (dashboard)

Mở `http://localhost:5173/test-lab`. Chạy trọn vòng này bằng các nút:

1. Ban đầu: 1/4, bước 2 có nhãn **LIVE**, pill "Sandbox ready", **Lock workflow** mờ.
2. Bấm **Run step** → "Running…" khoảng 1 giây → **thất bại có chủ ý**: bước 2 viền
   đỏ, pill "Step needs attention", log đỏ, panel dưới "Fix this step".
3. Bấm **Re-generate** → pill "Step re-generated", nút **Re-test step**.
4. Bấm **Re-test step** → bước 2 đạt, 2/4, nút **Run next step**.
5. Sửa ô "Context for this step" (ví dụ đổi tên) → pill "Unsaved sample data", nút
   **Run with changes**; các chip biến bên dưới cập nhật, email chỉ hiện **tên miền**.
6. Bấm **Run with changes**, rồi **Run next step** → 4/4, pill "All tests passed",
   **Lock workflow** sáng lên.
7. Bấm **Lock workflow** → "Workflow locked": ô nhập chỉ đọc, mọi nút mờ, đồng hồ dừng.

Kiểm log: mốc giờ tăng dần, không lùi, không trùng giữa hai sự kiện cách nhau vài giây.
Tải lại trang để làm lại từ đầu.

---

## 6. Chạy tự động toàn bộ luồng extension (tuỳ chọn)

Khi dashboard đang chạy:

```bash
npx playwright install chromium   # chỉ lần đầu
npm run demo:e2e
```

Nên thấy: các dòng `• 1.` tới `• 8.` và dòng cuối
`session in storage: {… "captures":1}`. Ảnh chụp từng bước nằm trong `scripts/out/`.
Script dùng một hồ sơ Chrome tạm, không đụng Chrome thật của bạn.

---

## 6b. Không thấy toolbar?

Toolbar chỉ hiện trên trang `http://` hoặc `https://`. Không hiện trên `chrome://…`,
trang tab mới, Chrome Web Store, và PDF viewer.

1. Nhìn công tắc góc phải trên side panel: phải **xanh (On)**.
2. Bấm vào trang cần ghi một lần để tab đó là tab đang focus, rồi mới bấm
   **Start recording**. Extension ghi tab đang hoạt động của cửa sổ đó.
3. Nếu side panel hiện dòng đỏ "Could not attach…": tải lại (⌘R) tab đó rồi bấm lại.
4. Vẫn không được: `chrome://extensions` → TeachOnce → **Errors** / **service worker**
   và chụp màn hình.

Từ bản này, tab đã mở **trước khi** cài hoặc tải lại extension (↻) cũng tự có toolbar
mới — không cần tải lại tab nữa. Toolbar cũ còn sót từ bản trước được thay bằng bản
mới khi bấm Start.

## 7. Kiểm nhanh trước khi báo lỗi

```bash
npm run typecheck   # phải: không có "error TS"
npm run build       # phải: không có "error"
```

Khi báo lỗi, ghi: đang ở phần nào của hướng dẫn, bấm gì, thấy gì, và nên thấy gì.
Nếu là extension, mở `chrome://extensions` → TeachOnce → **service worker** hoặc
**Errors** và chụp màn hình lỗi.
