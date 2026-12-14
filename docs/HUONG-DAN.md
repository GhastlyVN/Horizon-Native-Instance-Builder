# Hướng dẫn Horizon Native Instance Builder

Builder tạo native client Horizon cho Windows và Linux cùng bộ native mod lấy từ registry chính thức, ghim theo đúng bản game build của Nightly đã chọn. Máy của bạn không phải tự biên dịch.

**Đầu ra đã được sửa:** artifact chứa thư mục instance thật theo cấu trúc `instances/<id>/`, không còn bắt bạn khôi phục một file `instance.zip` bằng chức năng Import/Restore.

## 1. Dữ liệu instance

Backup Horizon đặt tại:

- `input/instance/instance.zip` (khuyến nghị), hoặc
- `input/instance/horizon.zip` (tên cũ vẫn hỗ trợ).

Đây là dữ liệu instance như thế giới, cấu hình và dữ liệu người chơi. Builder kiểm tra ZIP, sau đó giải nén nội dung vào thư mục instance mới. File ZIP nguồn vẫn được giữ nguyên trong repo; checksum của nó được ghi vào manifest.

## 2. Bộ mod

Workflow tải phiên bản registry mới nhất từ `horizon-rust.github.io/horizon-mods`, kiểm tra SHA-256 và `horizon-mod.toml` của từng gói `.hmod`.

Danh sách mod đang yêu cầu:

- AppleSkin (`appleskin_hzn`)
- Freecam Plus (`freecam_plus`)
- Inventory Blur (`inventory_blur`)
- Map Preview (`map_preview`)
- Durability (`durability`)
- Chat Timestamps (`chattimestamps`)
- Dynamic FPS (`dynamicfps`)
- Centered Crosshair (`centered_crosshair`)
- Gamma (`gamma`)
- ImFast (`imfast`)

Registry hiện ghim tương thích theo bản game (`game: "26.3"`), không còn báo cáo native-health theo từng commit. Danh sách thực tế đã build được ghi trong artifact `registry-mod-selection`.

## 3. Quét phiên bản Horizon và cập nhật mod

Workflow **Refresh Horizon versions and native mods** tự chạy mỗi tuần (thứ Hai) và cũng có thể chạy thủ công trong Actions. Nó quét các bản Nightly trên GitHub `GhastlyVN/horizon` (fork có Ely.by), lưu danh sách vào `catalog/horizon-versions.json`, rồi đồng bộ các gói `.hmod` mới nhất từ registry chính thức cho đúng bản game. Mod cũ sẽ được thay bằng bản mới trong `registry/mods/`, kèm checksum và phiên bản trong `registry/mods-index.json`.

Nếu registry thiếu gói hoặc checksum không khớp, workflow dừng và không đưa mod chưa xác minh vào repo.

## 4. Chọn phiên bản để build

Trong **Actions → Build Horizon Native Instance → Run workflow**:
- `horizon_ref`: nhập `elyby-nightly` (mặc định) để chọn bản Ely.by mới nhất, hoặc chọn tag như `elyby-nightly-2026-11-22-f1bb66f` từ `catalog/horizon-versions.json`.
- `horizon_source_repository`: để trống dùng `GhastlyVN/horizon` (fork có Ely.by); muốn dùng repo khác thì ghi `OWNER/REPO`.
- `build_targets`: `auto` (mặc định) chỉ build nền tảng mà bản Nightly thực sự phát hành (fork Ely.by chỉ có Windows nên chạy chỉ build Windows). Muốn ép build Linux thì chọn `linux-x86_64`, nhưng phải dùng `horizon_ref=nightly` với `horizon_source_repository` trống (upstream).
- `include_native_mods`: bật khi muốn build mod từ registry cho bản game của Nightly đã chọn. Tắt nếu muốn build core-only.
- `mods_release_tag`: (tuỳ chọn) tag Release trong repo này chứa các gói `.hmod` của riêng bạn. Khi đặt, bộ mod này thay thế registry — dùng khi muốn chơi mod tự viết trên máy yếu mà không cần Rust cục bộ. `.hnmod` cũ không build được: hãy đóng gói lại thành `.hmod` (gốc `horizon-mod.toml` có bảng `[native]`, kèm `src/`), tải lên Release rồi dispatch lại.
- `mods_asset_pattern`: mẫu tên asset cho `mods_release_tag`, mặc định `*.hmod`.
- Các phiên bản cũ vẫn phải khớp Minecraft version trong `research-lock.json`; nếu không, bước xác minh Minecraft sẽ từ chối build.

## 5. Chạy build

1. Mở repo Horizon Native Instance Builder.
2. Chọn **Actions → Build Horizon Native Instance → Run workflow**.
3. Để `minecraft_version` là `26.3` nếu vẫn khớp lock của Nightly.
4. Để trống `minecraft_release_tag` để runner tự tải runtime từ Mojang.
5. Chạy workflow và chờ Windows, Linux cùng bước xác minh hoàn tất.

## 6. Cài instance vào Horizon

Tải artifact `horizon-instance-windows-x86_64` và giải nén **một lần**. Bên trong sẽ có:

- `instances/horizon-native-<commit7>/`: thư mục instance thật, chứa dữ liệu đã giải nén.
- `native-build/windows-x86_64/horizon-client.exe`: native client.
- `native-build/windows-x86_64/*.dll`: thư viện native client nạp từ cạnh chính nó.
- `native-build/windows-x86_64/native-mod-packages/`: các gói mod native đã build.
- `build-inputs/mods/`: các gói `.hmod` dùng để build.
- `build-manifest.json`: checksum và thông tin nguồn build.
- `README-INSTALL.txt`: hướng dẫn cài.

Thực hiện:

1. Chép nguyên thư mục `horizon-native-<commit7>` vào `GAME_HOME/instances/` của Horizon. Không chép vào thư mục cài chương trình launcher.
2. Mở PowerShell tại thư mục artifact và chạy:

       $build = horizon-launcher --json import-build "native-build/windows-x86_64/horizon-client.exe" --trust-unsigned | ConvertFrom-Json
       horizon-launcher instance version "horizon-native-<commit7>" $build.imported
       horizon-launcher instance select "horizon-native-<commit7>"

   Thay `<commit7>` bằng đúng tên thư mục trong artifact. Lệnh đầu trả về tag imported thật theo ngày và hash binary; không được tự đoán tag từ commit Horizon.
3. Native client là chương trình mỏng: chép `.dll` và `native-mod-packages/` vào đúng thư mục version vừa import:

       $version = Join-Path (Join-Path $env:APPDATA 'horizon-launcher') "versions/$($build.imported)"
       Copy-Item "native-build/windows-x86_64/*.dll" $version
       Copy-Item "native-build/windows-x86_64/native-mod-packages" $version -Recurse

4. Mở Horizon Launcher. Instance mới sẽ xuất hiện trong danh sách và dùng native client vừa import.

**Lưu ý quan trọng:** thư mục game của instance nằm trong `GAME_HOME/instances/`, nhưng native version và metadata chọn version được Horizon lưu ở khu vực dữ liệu riêng. Vì vậy thư mục instance có thể chép thẳng vào `instances`, còn hai lệnh CLI là bước cần thiết để đăng ký native client và gắn nó với instance.

## 7. Bảo mật

Native mod là mã Rust chạy với quyền của người dùng, không được sandbox. Chỉ import binary và mod mà bạn tin cậy. Hãy thử khởi chạy trước khi dùng với thế giới quan trọng.

Windows và Linux x86_64 được cấu hình; macOS chưa được xác minh.
