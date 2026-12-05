# chatplayer 操作面板

為 [ting1322/chat-player](https://github.com/ting1322/chat-player) 製作的 Windows 圖形化操作介面。
不需要手打命令列，用點選或拖曳就能把 yt-dlp / ytarchive 下載的直播影片與 `live_chat.json` 轉成可離線播放、聊天室會跟著影片捲動的 `.htm`。

除了組合參數呼叫 `chatplayer.exe`，另外加上：抓聊天室（補下載）、YouTube 備援、純聊天室、修復舊 htm、滿版顯示、本機播放伺服器等功能。

> 本專案是第三方的非官方 GUI，轉檔功能由原專案 chat-player 提供。

### 播放效果

<img src="docs/screenshots/player.webp" alt="產生的 htm 播放畫面：左側影片、右側同步捲動的聊天室（滿版顯示）">

產生的 htm 用瀏覽器開啟後，影片在左、聊天室在右並跟著影片時間捲動，會員貼圖與徽章都能離線顯示（圖為滿版顯示、直式影片）。

<sub>畫面擷取自 [白河しらせ](https://www.youtube.com/channel/UCpa3ff1zCBfEqua3xD9pXsg) 的直播，著作權屬原頻道所有。</sub>

### 操作介面

<img src="docs/screenshots/convert.png" width="600" alt="轉換分頁">

## 下載與執行

1. 到 [Releases](https://github.com/kaminomono/chat-player-gui/releases/latest) 下載 zip，解壓出 `chatplayer操作面板.exe`。
2. 直接雙擊執行，免安裝 Python。
3. 第一次使用時，按「下載最新版」自動取得 `chatplayer.exe`，或按「選擇」指定已有的檔案。

系統需求：Windows 10 / 11（64 位元）。

## 事前準備

影片已經下載好但沒有聊天室（例如用 ytarchive 錄的），可以用「抓聊天室」分頁補下載。

或是用 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 下載影片時直接加上聊天室參數：

```
--write-subs --sub-langs live_chat
```

會得到 `影片.mp4`（或 `.webm`）與 `影片.live_chat.json`。
chat-player 只能播放 `mp4` / `webm`，`mkv` 無法在瀏覽器播放。

## 功能總覽

| 分頁 | 用途 |
|---|---|
| 抓聊天室 | 用 yt-dlp 替已下載的影片補抓聊天室 json，支援會員限定（cookies） |
| 轉換 | 影片 + 聊天室 json → htm，可單一檔案或整個資料夾批次處理 |
| 純聊天室 | 只有聊天室 json、沒有影片時使用，htm 直接用 YouTube 嵌入播放 |
| 修復 | 升級舊 htm 的播放器、補上顯示修正與 YouTube 備援、修復破圖、補時間偏移 |
| 播放 | 用本機伺服器開啟 htm，避開 YouTube 嵌入的錯誤 153 |

共用功能：

- 主程式「下載最新版」會顯示進度並自動解壓；「版本」顯示目前 `chatplayer.exe` 的版本
- yt-dlp / deno 可一鍵下載或更新；程式同資料夾或 PATH 裡有的話自動帶入（新版 yt-dlp 抓 YouTube 需要 deno 這類 JS 執行環境）
- **拖曳加入**：檔案或資料夾放到欄位上就填入該欄位，放到其他地方依目前分頁與副檔名自動判斷
- 視窗下方的紀錄區顯示執行過程、結果統計與錯誤，可「匯出紀錄」存成 .txt
- 設定自動存到 exe 旁的 `chatplayer_gui.json`

### 抓聊天室

<img src="docs/screenshots/fetch-chat.png" width="600" alt="抓聊天室分頁">

替已經下載好的影片補下載聊天室紀錄（呼叫 yt-dlp）。

- 選單一影片或整個資料夾（可含子資料夾），支援 mp4 / mkv / ts / webm / m4v / mov / flv / avi
- 影片網址或 ID 留空 = 從檔名取 11 碼影片 ID
- 已有聊天室的影片會略過；Dry-run 只列出指令不下載
- 暫時性錯誤（`The page needs to be reloaded`、HTTP 429 / 503、逾時）會等 10 秒、30 秒自動重試
- **重抓失敗項目**：只重新抓上次失敗的影片；私人、已下架或不存在的影片不列入
- **Cookies**：會員限定影片可用 cookies 檔案或瀏覽器（建議 Firefox）。預設只在偵測到會員限定時才帶 cookies 重試；cookies 檔案只交給 yt-dlp 暫時副本，原檔不會被改寫
- 檔名過長無法存檔時，依序改存 `影片檔名.json`、`日期-影片ID.live_chat.json`，其他分頁都能自動配對
- 可勾選完成後自動轉換成 htm（沿用「轉換」分頁的設定）
- 第一次使用時會自動匯入舊版「YouTube 直播聊天室補下載工具」的設定

轉換成 htm 時仍只支援 mp4 / webm。

### 轉換

- chat json 留空時自動尋找：先找同檔名的 `.live_chat.json` 或 `.json`，找不到再用檔名中的 11 碼影片 ID 比對
- 同資料夾有 `set-list.txt` 時自動帶入時間軸
- 即時顯示完整指令預覽，可一鍵複製
- **加入 YouTube 備援**：播放時找不到本機影片，自動改用 YouTube 嵌入（影片 ID 從檔名判斷，判斷不出來時改從聊天室資料取得）
- **套用顯示修正**：滿版顯示、直式影片大小、會員徽章大小（chat-player 1.2.0 起已內建，產生的 htm 會自動略過，不會重複加上）
- 「不下載貼圖」時 chat-player 不會套用時間偏移，本程式會在產生後自動補上

| 欄位 | 對應參數 | 說明 |
|---|---|---|
| 影片檔 / 資料夾 | 位置參數 | 資料夾模式處理其中所有 `.mp4` / `.webm` |
| chat json | `-chat-json` | 留空 = 自動配對 |
| 時間軸 txt | `-set-list` | 格式如 `0:25:00 第一首` |
| 輸出目錄 / 輸出檔名 | `-out-dir` / `-output` | 留空 = 影片旁、同檔名（建議留空） |
| 時間偏移秒 | `-offset` | 負數：直播開始前就開始抓聊天室（例如 `-15959`）；正數：開播後才開始抓 |
| 強制深色 / 不下載貼圖 / 分離 js/css | `-force-dark` / `-no-download-pic` / `-split-res` | 對應 chat-player 參數 |

### 純聊天室

<img src="docs/screenshots/chat-only.png" width="600" alt="純聊天室分頁">

- 選單一 `.live_chat.json` 或資料夾，htm 輸出在 json 旁邊
- 影片網址或 ID 留空 = 從檔名取 11 碼 ID；單一檔案時可貼 YouTube 網址
- 時間偏移、深色、貼圖等設定沿用「轉換」分頁
- 標題或檔名含 shorts / 縦型 / 直式 時預設用直式顯示

### 修復

<img src="docs/screenshots/repair.png" width="600" alt="修復分頁">

修復已經產生的 htm（包含舊版 chat-player 產生的），可選單一 htm 或整個資料夾。重複修復不會疊加，沒有變化的檔案不會改寫。

- **升級播放器**：用目前的 `chatplayer.exe` 產生新範本，搬入舊 htm 的影片、聊天室與時間軸（套用 v1.0.3～v1.2.0 的修正，例如黑白切換按鈕、會員禮物顯示、直式影片修正；1.2.0 起內建滿版顯示）。主程式是 1.2.0 以上時，建議舊 htm 都升級
- **套用顯示修正**：只用在沒有升級的舊版 htm；htm 已是 1.2.0 以上時不會加上，並會自動移除先前加過的顯示修正（兩套滿版同時運作會衝突）
- **加入 / 更新 YouTube 備援**
- **修復缺失圖片**：找出不存在或損壞（404 網頁被存成 .png）的貼圖與徽章，依序從原始 json、同資料夾其他 htm / json、「補圖搜尋資料夾」補回
- 自動找不到的圖片會列在清單中，可展開看出現在哪些影片與首次出現時間，再手動指定圖片
- **YouTube 已移除的貼圖**：直播主刪除或替換會員貼圖後，之後下載的聊天室只剩「□」文字，沒有 ID 與網址，無法還原；修復時會列為「已移除貼圖」並顯示處數，方便確認不是漏修。只有以前下載的聊天室 json 才保留原貼圖，請勿用重新下載的版本覆蓋
- **時間偏移**：補上舊版負數 offset 或「不下載貼圖」時沒生效的偏移
- **修改前備份**：原 htm 存到旁邊的 `htm備份` 資料夾

### 播放（避開 YouTube 錯誤 153）

<img src="docs/screenshots/play.png" width="600" alt="播放分頁">

直接雙擊 htm（`file://`）時瀏覽器不會送出 Referer，YouTube 嵌入會顯示「錯誤 153」。
改用本機伺服器（`http://127.0.0.1`）開啟就能正常播放，本機影片也照常播放。

- 伺服器只接受本機連線，只開放經由本程式開啟過的 htm 所在資料夾
- 埠號預設 18765，建議固定不變（瀏覽器記住的滿版、聊天室寬度設定跟著網址記錄）
- 把 `.htm` 的預設開啟程式設為 `chatplayer操作面板.exe`，之後雙擊 htm 就會自動用伺服器開啟；程式已在執行時會交給執行中的視窗處理

## 播放網頁的操作

chat-player 1.2.0 以上產生（或升級）的 htm 已內建以下功能；更舊的 htm 需要勾選「套用顯示修正」產生，或用修復分頁套用。
兩者操作相同，但瀏覽器記住的滿版選擇與聊天室寬度分開記錄，升級後需重新設定一次。

- **滿版顯示**（預設）：影片填滿左側，聊天室固定在右側；拖曳聊天室左緣可調整寬度並記住
- `F2`：切換滿版 / 一般顯示
- `H`：顯示 / 隱藏聊天室（滿版時）
- YouTube 備援時，說明列有「在 YouTube 開啟目前時間點」與「切換直式／橫式」按鈕

游標在 YouTube 播放器內時快捷鍵會被 YouTube 接收，請先點一下聊天室或空白處。

## 從原始碼執行 / 打包

原始碼在 [`gui/`](gui/)：

| 檔案 | 說明 |
|---|---|
| `gui.py` | 程式原始碼 |
| `打包exe.bat` | 打包成 `chatplayer操作面板.exe`（以 Big5 編碼儲存） |
| `neko33suki.ico` | 程式圖示 |
| `使用說明書.txt` | 完整使用說明 |

- 需要 Python 3.10 以上（安裝時勾選 tcl/tk）
- 雙擊 `打包exe.bat` 即可打包，會自動建立虛擬環境並安裝 pyinstaller、certifi、pillow、tkinterdnd2
- 直接執行 `gui.py` 時，沒有 pillow 只是不縮圖，沒有 tkinterdnd2 只是不能拖曳

## 常見問題

**YouTube 備援顯示錯誤 153？**
用「播放」分頁的本機伺服器開啟，或把 htm 的開啟方式設為本程式。

**聊天室的貼圖 / 徽章顯示成破圖？**
用修復分頁勾選「修復缺失圖片」。原網址已失效時，在「補圖搜尋資料夾」指定同頻道較新的錄影資料夾；還找不到再手動指定。

**會員貼圖顯示成 □，修復也沒有報錯？**
這是 YouTube 已移除的貼圖（直播主刪除或替換了會員貼圖），聊天室資料裡只剩「□」文字，無法還原。修復時會列在清單的「已移除貼圖」。

**舊的 htm 沒有黑白切換按鈕、直式影片顯示不正常？**
主程式更新到 1.2.0 以上後，在修復分頁勾選「升級播放器」即可（滿版等功能已內建）；主程式是舊版時，勾選「升級播放器」與「套用顯示修正」。

**抓聊天室失敗？**
先按 yt-dlp 的「下載／更新」更新到最新版，並確認有 deno。會員限定影片需要設定 cookies；Chrome / Edge 新版常讀不到 cookies，建議用 Firefox 或匯出 `cookies.txt`。
一直出現 `The page needs to be reloaded` 時，最常見的原因是 yt-dlp 版本太舊（YouTube 改版後，舊版帶 cookies 時會出現這個錯誤）：先按 yt-dlp 的「下載／更新」更新到最新版，仍不行再關閉 Firefox 後按「重抓失敗項目」，或改用匯出的 `cookies.txt`。
開始抓取時紀錄區會列出實際使用的 yt-dlp 路徑與版本，版本超過 30 天會提醒更新。

**聊天室時間和影片對不上？**
產生時調整「時間偏移秒」；已產生的 htm 用修復分頁的「時間偏移秒」補上。

**拖曳沒有反應？**
以系統管理員身分執行時，Windows 不允許從一般權限的檔案總管拖曳進來。

**無法儲存設定？**
不要把 exe 放在需要管理員權限的位置（例如 `C:\Program Files`）。

更多細節見 [使用說明書](gui/使用說明書.txt)。

## 致謝

- [ting1322/chat-player](https://github.com/ting1322/chat-player)：實際負責轉檔的原專案
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)：下載影片與聊天室紀錄

## 授權

MIT
