# PeekTodo – nhắc việc nổi trên màn hình

App nhắc việc nhỏ, chạy được trên **Ubuntu** và **macOS**:

- Luôn nổi trên mọi cửa sổ, hiện trên mọi workspace/Space, không chiếm chỗ trên dock.
- Danh sách việc bị **làm mờ** ngay khi chuột rời cửa sổ, rê chuột vào thì hiện rõ. Có thể chọn chỉ hiện rõ **việc đang trỏ chuột** (menu ⋮ → *Chỉ hiện rõ việc đang trỏ chuột*).
- **Định dạng chữ**: bôi đen chữ khi thêm/sửa việc sẽ hiện thanh định dạng nổi (đậm, nghiêng, gạch chân, gạch ngang, tô sáng 4 màu, màu chữ, xoá định dạng).
- Giao diện tiếng Việt hoặc tiếng Anh (menu ⋮ → *Ngôn ngữ / Language*).
- Kéo mép/góc cửa sổ (hoặc góc chấm ở dưới phải) để đổi kích thước tuỳ ý.
- Dữ liệu lưu trong SQLite: `~/.local/share/peektodo/peektodo.db` (Linux) hoặc `~/Library/Application Support/peektodo/peektodo.db` (macOS, qua `XDG_DATA_HOME`).

## Chạy / cài đặt

### Ubuntu

Chỉ cần Python 3 + PyQt5 (`sudo apt install python3-pyqt5`, Ubuntu thường có sẵn).

```bash
python3 peektodo.py                 # chạy thử
python3 peektodo.py --install       # thêm vào menu ứng dụng + tự chạy khi đăng nhập
python3 peektodo.py --install --no-autostart
python3 peektodo.py --uninstall     # gỡ shortcut/autostart, giữ nguyên dữ liệu
```

### macOS

Cần Python 3.9+ và PyQt5 (wheel arm64 có sẵn trên PyPI) cùng PyObjC để bám vào Cocoa:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install "PyQt5>=5.15,<6" pyobjc-framework-Cocoa
python peektodo.py                  # chạy thử
python peektodo.py --install        # tạo ~/Applications/PeekTodo.app + tự chạy khi đăng nhập
python peektodo.py --uninstall      # gỡ .app và Login Item, giữ nguyên dữ liệu
```

Trên macOS app chạy dạng **menu-bar app** (không có icon trên Dock, không hiện trong Cmd-Tab): biểu tượng nằm ở góc trên phải thanh menu, bấm để ẩn/hiện cửa sổ.

Chạy lại app khi đang mở sẽ chỉ đưa cửa sổ lên trước, không mở thêm bản thứ hai.

## Sử dụng

| Thao tác | Cách làm |
|---|---|
| Thêm việc | Gõ vào ô dưới cùng, Enter (`Ctrl+N` / `⌘N` để focus, `Shift+Enter` xuống dòng) |
| Đánh dấu xong | Bấm vòng tròn bên trái |
| Sửa | Nhấp đúp vào việc. Enter hoặc click ra chỗ khác để lưu, Esc để huỷ |
| Định dạng chữ | Khi thêm/sửa: bôi đen chữ → thanh định dạng hiện phía trên; hoặc chuột phải → *Tô sáng* / *Màu chữ* / *Xoá định dạng*. Phím tắt: `Ctrl/⌘+B` đậm, `Ctrl/⌘+I` nghiêng, `Ctrl/⌘+U` gạch chân, `Ctrl/⌘+Shift+S` gạch ngang, `Ctrl/⌘+H` tô vàng |
| Xoá | Nút × khi rê chuột vào việc |
| Đổi thứ tự | Nhấn giữ việc rồi kéo lên/xuống, thả để đặt (`Esc` để huỷ; kéo sát mép để tự cuộn). Hoặc chuột phải → *Chuyển lên/xuống* |
| Đặt giờ nhắc | Chuột phải vào việc → *Nhắc lúc* |
| Di chuyển cửa sổ | Kéo tiêu đề hoặc chỗ trống |
| Cỡ chữ | `Ctrl/⌘` + lăn chuột, `Ctrl/⌘` `+`/`-`/`0` |
| Tuỳ chọn | Nút ⋮ hoặc chuột phải vào tiêu đề: mức làm mờ, chỉ hiện rõ việc đang trỏ chuột, độ trong suốt, giao diện (Tối/Sáng/Giấy nhớ vàng), cỡ chữ, ngôn ngữ, ẩn việc đã xong, luôn nổi trên cùng, hiện trên mọi workspace, khởi động cùng máy, thoát |

Đến giờ nhắc: hiện thông báo của hệ thống (GNOME Notification trên Ubuntu, Notification Centre trên macOS), chấm trên tiêu đề và giờ nhắc của việc chuyển màu đỏ.

## Ghi chú

- **Ubuntu/Wayland**: app tự chạy qua XWayland vì GNOME chỉ cho cửa sổ X11 "luôn nổi trên cùng".
- **macOS**: `Qt.Tool` (cách giữ cửa sổ khỏi dock trên Ubuntu) lại là panel tự ẩn khi click sang app khác, nên bản macOS dùng cửa sổ không viền + `NSApplicationActivationPolicyAccessory` và tự bật `CanJoinAllSpaces`. Phần này nằm trong `peektodo_mac.py`; thiếu PyObjC thì app vẫn chạy, chỉ mất thông báo cửa sổ nổi và Login Item.
- **Rê chuột khi đang làm việc ở app khác**: trên macOS cửa sổ không phải app đang focus **không nhận** enter event, nên việc đọc danh sách dựa vào vòng quét con trỏ (`pointer_poll_supported()`), chạy trên X11 và macOS, tắt trên Wayland/offscreen.
- Biểu tượng ở khay hệ thống / thanh menu dùng để ẩn/hiện cửa sổ.
- **Viền 7px để kéo giãn**: trên macOS, vùng trong suốt hoàn toàn của cửa sổ layered bị **click xuyên qua** — bấm vào viền là app phía sau nhận click, kéo viền không giãn được. `paintEvent` vì thế tô vành viền bằng alpha 1/255: không nhìn thấy, nhưng vẫn nhận chuột. Chỉ vành viền được tô nên góc bo và bóng đổ giữ nguyên; trên Linux không tô gì.
- **Thông báo trên macOS**: `NSUserNotification` vẫn còn trong AppKit nhưng macOS hiện tại không hiển thị nó nữa (đối tượng vào `deliveredNotifications` với `presented = false`, không có banner). `UNUserNotificationCenter` thì cần một `.app` bundle thật — chạy bằng Python trần sẽ ném `bundleProxyForCurrentProcess is nil`. Vì vậy `notify()` dùng `osascript` (`display notification`) và tự escape dấu `"`/`\` trong nội dung việc; nếu `osascript` lỗi thì rơi về balloon của tray.
- Chạy test: `python3 -m unittest discover -s tests` (Linux/macOS, dùng Qt offscreen).

---

English version: [README.md](README.md)
