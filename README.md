# TH Draft – bản vẽ kỹ thuật liên kết SketchUp

## Cài đặt
1. Cài Python 3.9+ (python.org; trên Windows nhớ giữ tick "tcl/tk"). Không cần thư viện ngoài.
2. SketchUp: chép `TH_DraftLink.rb` vào thư mục Plugins, khởi động lại SketchUp.
   (Plugin cũ `TH_BanVeTuDong.rb` vẫn dùng độc lập được.)
3. Chạy `chay_THDraft.bat` (Windows) hoặc `chay_THDraft.sh` (Mac/Linux) – lần đầu để app ghi
   thông tin kết nối vào thư mục `~/THDraft`.

## Quy trình
1. Trong SketchUp chọn Group/Component → Extensions > TH Draft (liên kết) > **Gửi sang TH Draft**.
2. TH Draft tự nạp dữ liệu và tạo bộ bản vẽ A3. Sửa model rồi gửi lại → bản vẽ + dim tự cập nhật.
3. Bật **Liên kết trực tiếp** trong SketchUp để bấm *Kết nối SketchUp > Yêu cầu SketchUp xuất lại* từ app.
4. Thử không cần SketchUp: `python3 make_sample.py` rồi *Tệp > Mở dữ liệu SketchUp* chọn file mẫu.

## Thao tác chính
- Chuột giữa/phải kéo = pan, lăn chuột = zoom, `F` = vừa màn hình, `Ctrl+Z` = hoàn tác, `Delete` = xóa.
- Dim ngang/đứng/song song: click 2 đỉnh (bắt dính) trên cùng một hình chiếu; giá trị đọc trực tiếp từ kích thước SketchUp.
- Mặt cắt: chọn công cụ *Mặt cắt*, click 2 điểm trên hình MẶT BẰNG → tự thêm hình mặt cắt + ký hiệu trên mặt bằng.
- *Bản vẽ > Chèn bảng kê chi tiết*: bảng kích thước các chi tiết lấy từ SketchUp.
- Xuất SVG / DXF (DXF mở được trong AutoCAD, BricsCAD, LibreCAD...). PDF: mở SVG bằng trình duyệt/Inkscape rồi In > PDF.

## Tạo file .exe (không cần cài Python khi dùng)
- Cách 1 (máy Windows có Python): bấm đúp `build_exe.bat` → file `dist\THDraft.exe`.
- Cách 2 (không cần Python): đưa thư mục này lên một kho GitHub riêng, vào tab Actions >
  "Build THDraft.exe" > Run workflow, tải `THDraft-exe` về.
- Chạy `THDraft.exe` một lần để kết nối; plugin `TH_DraftLink.rb` sẽ tự mở được exe này.
