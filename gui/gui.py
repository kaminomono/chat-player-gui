import json, signal, os, sys, re, ssl, time, ctypes, subprocess, threading, queue, zipfile, io
import hashlib, shutil, tempfile, secrets, mimetypes, webbrowser
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES  # 拖曳加入檔案（打包時以 --collect-all tkinterdnd2 帶入）
except ImportError:
    TkinterDnD = None
from pathlib import Path

VERSION = "20261206"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
CFG = APP_DIR / "chatplayer_gui.json"
ZIP_URL = "https://github.com/ting1322/chat-player/releases/latest/download/chatplayer-windows-x86-64.zip"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---- 更新本程式 ----
GUI_REPO = "kaminomono/chat-player-gui"
GUI_API = os.environ.get("CPGUI_UPDATE_API") or f"https://api.github.com/repos/{GUI_REPO}/releases/latest"
GUI_RELEASES = f"https://github.com/{GUI_REPO}/releases/latest"
UPDATE_ARG = "--finish-update"   # 更新小幫手：等舊程式結束 → 換上新 exe → 啟動新版
UPDATED_ARG = "--updated"        # 新版啟動時帶的參數：在紀錄顯示已更新
HELPER_PREFIX = "cpgui_update_"  # 更新小幫手放在 %TEMP%（舊程式 exe 的複本），下次啟動時清掉


def _msgbox(text, title="chat-player GUI 更新"):
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def finish_update(target, new, pid):
    """以 %TEMP% 內的舊版複本執行：等原本的程式結束、檔案解除占用後，把新 exe 換上並啟動"""
    deadline = time.time() + 120
    last = None
    while time.time() < deadline:
        try:
            os.replace(new, target)
            break
        except OSError as e:  # 舊程式還沒完全結束（exe 被占用），稍後再試
            last = e
            time.sleep(0.5)
    else:
        _msgbox(f"更新失敗：無法取代\n{target}\n\n{last}\n\n新版已下載為\n{new}\n"
                "可關閉所有 chat-player GUI 後，手動把它改名取代原檔。")
        return
    try:
        subprocess.Popen([target, UPDATED_ARG], cwd=os.path.dirname(target), close_fds=True)
    except OSError as e:
        _msgbox(f"已更新，但無法自動啟動新版：{e}\n請手動開啟\n{target}", "chat-player GUI 更新")


if len(sys.argv) >= 5 and sys.argv[1] == UPDATE_ARG:
    finish_update(sys.argv[2], sys.argv[3], sys.argv[4])
    sys.exit(0)


def cleanup_update_helpers():
    """刪掉 %TEMP% 留下的更新小幫手（正在執行的刪不掉，下次再清）"""
    try:
        me = os.path.normcase(os.path.abspath(sys.executable))
        for p in Path(tempfile.gettempdir()).glob(HELPER_PREFIX + "*.exe"):
            if os.path.normcase(str(p)) != me:
                try: p.unlink()
                except OSError: pass
    except OSError:
        pass
LC = ".live_chat.json"
ID_CH = "A-Za-z0-9_-"
VIDEO_EXT = (".mp4", ".webm")
BACKUP_DIR = "htm備份"

DEFAULTS = dict(exe="", target="", chat_json="", set_list="", out_dir="",
                output="", offset="0", no_pic=False, split=False, dark=False,
                open_after=True, dl_dir="", id_match=True, yt_fallback=True,
                chat_target="", chat_vid="",
                fix_target="", fix_json="", fix_vid="", fix_yt=True, fix_img=True,
                fix_backup=True, fix_upgrade=True, fix_offset="0", fix_theme="沿用原檔",
                fix_alt_dir="", disp_fix=True, play_target="", srv_port="18765",
                ytdlp="", deno="", fetch_target="", fetch_vid="", fetch_recursive=False,
                fetch_dry=False, fetch_convert=False, cookie_source="none", cookie_browser="firefox",
                cookie_file="", cookie_auto=True)

cfg_err = None
try:
    loaded = json.loads(CFG.read_text("utf-8")) if CFG.exists() else {}
    if not isinstance(loaded, dict):
        raise ValueError("內容不是 JSON 物件")
except Exception as e:
    cfg_err = e
    loaded = {}
    try:
        CFG.replace(CFG.with_name(CFG.name + ".bad"))
    except OSError:
        pass
cfg = DEFAULTS | {k: v for k, v in loaded.items()
                  if k in DEFAULTS and type(v) is type(DEFAULTS[k])}

# 第一次使用「抓聊天室」時，匯入舊版「聊天室補下載工具」(fetch_live_chat_gui) 的設定
OLD_FETCH_CFG = APP_DIR / "live_chat_gui_config.json"
fetch_migrated = False
if "cookie_source" not in loaded and OLD_FETCH_CFG.is_file():
    try:
        old = json.loads(OLD_FETCH_CFG.read_text("utf-8"))
        for ok_, nk in (("folder", "fetch_target"), ("recursive", "fetch_recursive"), ("yt_dlp", "ytdlp"),
                        ("cookie_source", "cookie_source"), ("browser", "cookie_browser"),
                        ("auto_only", "cookie_auto"), ("cookies_file", "cookie_file")):
            if ok_ in old and type(old[ok_]) is type(DEFAULTS[nk]) and old[ok_] != "yt-dlp":
                cfg[nk] = old[ok_]
        fetch_migrated = True
    except (OSError, ValueError):
        pass

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("neko.chatplayer.gui")
except Exception:
    pass

# ====================================================================
# 本機播放伺服器（避開 YouTube 嵌入錯誤 153）
# file:// 開啟的 htm 不會送出 Referer，YouTube 嵌入播放器因此拒絕播放。
# 改由 http://127.0.0.1 提供 htm，瀏覽器就會正常送出 Referer。
# 只綁定 127.0.0.1；每個資料夾以隨機代碼對應，只開放經由本程式開啟過的資料夾。
# ====================================================================
LOCK = APP_DIR / "chatplayer_gui.server.json"  # 執行中伺服器的埠號與金鑰，給雙擊 htm 啟動的第二個程式使用
ARG_HTM = next((a for a in sys.argv[1:] if a.lower().endswith((".htm", ".html")) and os.path.isfile(a)), None)


def handoff_to_running(htm):
    """已有本程式在執行時，請它開啟 htm；成功回傳 True"""
    try:
        info = json.loads(LOCK.read_text("utf-8"))
        body = json.dumps({"key": info["key"], "path": os.path.abspath(htm)}).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/_open", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


if ARG_HTM and handoff_to_running(ARG_HTM):
    sys.exit(0)

HAS_DND = False
if TkinterDnD:
    try:
        root = TkinterDnD.Tk()
        HAS_DND = True
    except Exception:  # tkdnd 函式庫載入失敗時退回一般視窗
        root = tk.Tk()
else:
    root = tk.Tk()
root.title(f"chat-player GUI {VERSION}")
root.columnconfigure(0, weight=1)

V = {k: (tk.BooleanVar if isinstance(v, bool) else tk.StringVar)(value=cfg[k])
     for k, v in DEFAULTS.items()}
v_prev = tk.StringVar()
q = queue.Queue()
pq = queue.Queue()
uiq = queue.Queue()  # 背景執行緒要操作 Tk 時，把函式丟進來由主執行緒執行
P = {"total": 0}
_rematch = {"job": None, "last": cfg["target"]}
_rows = {}


def ui(fn):
    uiq.put(fn)


def snap():
    return {k: v.get() for k, v in V.items()}


def resource_path(name):
    base = getattr(sys, "_MEIPASS", Path(__file__).parent)
    return str(Path(base) / name)


try:
    root.iconbitmap(default=resource_path("neko33suki.ico"))
except Exception:
    pass


def nxt(parent):
    r = _rows.get(parent, 0); _rows[parent] = r + 1
    return r


def is_dir_mode():
    t = V["target"].get()
    return bool(t) and Path(t).is_dir()


def looks_like_id(s, sep=""):
    """結尾比對時避免把一般英文標題（如 _live_stream）誤認成 ID。
    符合任一條件才視為 ID：
    - 含數字，或有小寫緊接大寫（dQw4...）
    - 前面以 - 分隔（yt-dlp 預設檔名「標題-ID」）且同時有大小寫字母
      （例如 -UDJv_Qqohg、s_Fwa_POn_I：沒有數字、大小寫之間又隔著 _）
    - 前面以 - 分隔、全大寫且中間夾著 - 或 _（例如 -VNJTMFDTX-U）
    檔名判斷不出來時，轉換／修復會再從聊天室資料取 ID（id_from_chat）"""
    if re.search(r"\d", s) or re.search(r"[a-z][A-Z]", s):
        return True
    if sep != "-" or not re.search(r"[A-Z]", s):
        return False
    return bool(re.search(r"[a-z]", s)) or bool(re.search(r"[A-Z][-_][A-Z]", s))


ID_PARAM_RE = re.compile(r'"params":\s*"([A-Za-z0-9_%=-]{40,})"')


def id_from_chat(text, tries=30):
    """從聊天室資料（.live_chat.json 或 htm 內嵌的聊天室）取得影片 ID。
    每則訊息的 contextMenuEndpoint.params 是兩層 base64 的 protobuf，其中有 11 碼影片 ID；
    取前幾則中出現最多次的，避免單則解碼誤判。取不到回傳 None"""
    import base64
    from collections import Counter
    cnt = Counter()
    for p in ID_PARAM_RE.findall(text)[:tries]:
        try:
            outer = base64.urlsafe_b64decode(urllib.parse.unquote(p) + "==")
        except (ValueError, TypeError):
            continue
        for inner in re.findall(rb"[A-Za-z0-9_=-]{20,}", outer):
            try:
                d = base64.urlsafe_b64decode(inner.rstrip(b"=") + b"==")
            except (ValueError, TypeError):
                continue
            for m in re.findall(rb"\x0b([A-Za-z0-9_-]{11})", d):
                cnt[m.decode()] += 1
    if not cnt:
        return None
    vid, n = cnt.most_common(1)[0]
    return vid if n >= 2 or len(cnt) == 1 else None


def chat_head(p, size=1_000_000):
    """讀聊天室 json／htm 開頭一段（取 ID 用，不必整個讀進來）"""
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read(size)
    except OSError:
        return ""


def extract_id(stem):
    br = re.findall(rf"\[([{ID_CH}]{{11}})\]", stem)
    if br:
        return br[-1]
    tail = stem[-11:]
    if len(stem) >= 11 and re.fullmatch(rf"[{ID_CH}]{{11}}", tail):
        sep = stem[-12] if len(stem) > 11 else ""
        if (sep == "" or sep in "-_ .") and looks_like_id(tail, sep):
            return tail
    return None


def parse_vid(text):
    """網址或 ID -> ID；空白回傳 None，格式不符回傳空字串"""
    t = text.strip()
    if not t:
        return None
    if re.fullmatch(rf"[{ID_CH}]{{11}}", t):
        return t
    m = re.search(rf"(?:[?&]v=|youtu\.be/|/live/|/shorts/|/embed/)([{ID_CH}]{{11}})", t)
    return m.group(1) if m else ""


def safe_is_file(p):
    """檔名過長時連檢查存在都會出錯（Linux/NAS 的 ENAMETOOLONG、Windows 的無效檔名），視為不存在"""
    try:
        return Path(p).is_file()
    except OSError:
        return False


def is_live_chat_json(p):
    """檔案開頭是否為 yt-dlp 的聊天室紀錄（用來辨識檔名太長時改存的「影片檔名.json」）"""
    try:
        with open(p, "rb") as f:
            head = f.read(4096)
        return b'"replayChatItemAction"' in head or b'"addChatItemAction"' in head
    except OSError:
        return False


def chat_stem(name):
    """聊天室 json 去掉副檔名的部分：xxx.live_chat.json -> xxx；xxx.json -> xxx"""
    if name.endswith(LC):
        return name[:-len(LC)]
    return name[:-5] if name.lower().endswith(".json") else None


def is_chat_file(p):
    """.live_chat.json，或內容是聊天室的 .json（排除 yt-dlp 的 .info.json）"""
    n = Path(p).name
    if n.endswith(LC):
        return True
    return n.lower().endswith(".json") and not n.lower().endswith(".info.json") and is_live_chat_json(p)


def index_json(folder):
    """掃一次資料夾，建立 影片ID -> [json...]（新到舊）對照表"""
    idx = {}
    with os.scandir(folder) as it:
        for e in it:
            n = e.name
            if not (n.endswith(LC) or (n.lower().endswith(".json") and not n.lower().endswith(".info.json"))):
                continue
            if not e.is_file():
                continue
            vid = extract_id(chat_stem(n))
            if vid and (n.endswith(LC) or is_live_chat_json(e.path)):
                idx.setdefault(vid, []).append((e.stat().st_mtime, Path(e.path)))
    return {k: [p for _, p in sorted(v, reverse=True)] for k, v in idx.items()}


def find_json(video, id_match, idx=None):
    video = Path(video)
    exact = video.with_suffix(LC)
    if safe_is_file(exact):
        return exact, "檔名相同"
    short = video.with_suffix(".json")  # 檔名太長時「抓聊天室」改存的名稱
    if safe_is_file(short) and is_live_chat_json(short):
        return short, "檔名相同（.json）"
    if not id_match:
        return None, ""
    vid = extract_id(video.stem)
    if not vid:
        return None, ""
    if idx is None:
        idx = index_json(video.parent)
    cands = idx.get(vid, [])
    if not cands:
        return None, ""
    note = f"ID 相同 ({vid})"
    if len(cands) > 1:
        note += f"，有 {len(cands)} 個符合，取最新"
    return cands[0], note


def build(s, target=None, chat_json=None, batch=False):
    # s 為 snap() 的快照，背景執行緒也能安全使用
    cmd = [s["exe"]]
    dm = bool(s["target"]) and Path(s["target"]).is_dir()
    cj = chat_json if chat_json is not None else s["chat_json"]
    if cj and (batch or not dm): cmd += ["-chat-json", str(cj)]
    if s["set_list"] and not dm: cmd += ["-set-list", s["set_list"]]
    off = s["offset"].strip()
    if off and off != "0": cmd += ["-offset", off]
    if s["out_dir"]: cmd += ["-out-dir", s["out_dir"]]
    if s["output"]: cmd += ["-output", s["output"]]
    if s["no_pic"]: cmd.append("-no-download-pic")
    if s["split"]: cmd.append("-split-res")
    if s["dark"]: cmd.append("-force-dark")
    tgt = target or s["target"]
    if tgt: cmd.append(str(tgt))
    return cmd


def refresh(*_):
    st = "disabled" if is_dir_mode() else "normal"
    for w in (e_json, e_set) + tuple(b_json) + tuple(b_set):
        w.configure(state=st)
    v_prev.set(subprocess.list2cmdline(build(snap())))


def refresh_tabs(*_):
    # 資料夾模式時，只對單一檔案有意義的欄位停用
    for key, ws in (("chat_target", chat_single_ws), ("fix_target", fix_single_ws), ("fetch_target", fetch_single_ws)):
        t = V[key].get()
        st = "disabled" if t and Path(t).is_dir() else "normal"
        for w in ws:
            w.configure(state=st)


def save():
    try:
        CFG.write_text(json.dumps(snap(), ensure_ascii=False, indent=2), "utf-8")
        return True
    except OSError as e:
        log(f"設定檔儲存失敗: {e}")
        return False


def on_close():
    save()
    stop_server()
    root.destroy()


def pick(key, mode, types=None):
    init = V[key].get() or None
    if mode == "file":
        p = filedialog.askopenfilename(filetypes=types or [("All", "*.*")],
                                       initialdir=os.path.dirname(init) if init else None)
    else:
        p = filedialog.askdirectory(initialdir=init)
    if p: V[key].set(os.path.normpath(p))


def pick_target_file():
    pick("target", "file", [("Video", "*.mp4 *.webm"), ("All", "*.*")])


def pick_target_dir():
    pick("target", "dir")


def on_target_change(*_):
    # 手動輸入時每打一字都會觸發，延遲 400ms 再配對
    if _rematch["job"]:
        root.after_cancel(_rematch["job"])
    _rematch["job"] = root.after(400, rematch)


def rematch():
    """換影片時重新配對 chat json 與 set-list.txt（找不到就清空，避免沿用上一支的）"""
    _rematch["job"] = None
    t = V["target"].get()
    p = Path(t) if t else None
    if t == _rematch["last"] or not p or not p.is_file():
        return
    _rematch["last"] = t
    try:
        j, how = find_json(p, V["id_match"].get())
    except OSError as e:
        j, how = None, ""
        log(f"搜尋 json 失敗: {e}")
    if j:
        V["chat_json"].set(str(j)); log(f"自動帶入 json：{j.name}（{how}）")
    else:
        if V["chat_json"].get():
            log("找不到對應 json，已清空 chat json 欄位")
        V["chat_json"].set("")
    s = p.parent / "set-list.txt"
    if s.is_file():
        V["set_list"].set(str(s)); log(f"自動帶入時間軸：{s.name}")
    else:
        V["set_list"].set("")


def log(msg):
    txt.configure(state="normal"); txt.insert("end", msg + "\n")
    txt.see("end"); txt.configure(state="disabled")


def export_log():
    content = txt.get("1.0", "end-1c")
    if not content.strip():
        return messagebox.showinfo("提示", "紀錄是空的")
    p = filedialog.asksaveasfilename(
        title="匯出紀錄", defaultextension=".txt", initialdir=str(APP_DIR),
        initialfile=time.strftime("chatplayer_log_%Y%m%d_%H%M%S.txt"),
        filetypes=[("文字檔", "*.txt"), ("All", "*.*")])
    if not p:
        return
    try:
        header = f"chat-player GUI {VERSION}　匯出時間 {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        Path(p).write_text(header + content.replace("\n", "\r\n") + "\r\n", "utf-8-sig")
        log(f"紀錄已匯出：{p}")
    except OSError as e:
        messagebox.showerror("匯出失敗", str(e))


def clear_log():
    txt.configure(state="normal"); txt.delete("1.0", "end"); txt.configure(state="disabled")


MB = 1024 * 1024


def handle_progress(ev):
    kind = ev[0]
    if kind == "start":
        total = ev[1]
        P["total"] = total
        pb.stop()
        pb_frame.grid()
        b_dl.configure(state="disabled")
        if total:
            pb.configure(mode="determinate", maximum=total, value=0)
            pb_lbl.configure(text=f"0 / {total / MB:.1f} MB")
        else:
            pb.configure(mode="indeterminate")
            pb.start(15)
            pb_lbl.configure(text=ev[2] if len(ev) > 2 else "處理中…")
    elif kind == "prog":
        done, total = ev[1], P["total"]
        if total:
            pb["value"] = done
            pb_lbl.configure(text=f"{done / MB:.1f} / {total / MB:.1f} MB ({done * 100 // total}%)")
        else:
            pb_lbl.configure(text=f"{done / MB:.1f} MB")
    elif kind == "text":
        pb.configure(mode="indeterminate"); pb.start(15)
        pb_lbl.configure(text=ev[1])
    elif kind == "end":
        pb.stop()
        pb_frame.grid_remove()
        b_dl.configure(state="normal")


def poll():
    try:
        while True: log(q.get_nowait())
    except queue.Empty:
        pass
    try:
        while True: handle_progress(pq.get_nowait())
    except queue.Empty:
        pass
    try:
        while True: uiq.get_nowait()()
    except queue.Empty:
        pass
    root.after(100, poll)


def make_ssl_contexts():
    ctxs = [("系統憑證", ssl.create_default_context())]
    try:
        import certifi
        ctxs.append(("certifi", ssl.create_default_context(cafile=certifi.where())))
    except Exception:
        pass
    return ctxs


def read_with_progress(r):
    total = int(r.headers.get("Content-Length") or 0)
    pq.put(("start", total, "下載中…"))
    buf = bytearray()
    while True:
        chunk = r.read(65536)
        if not chunk:
            break
        buf += chunk
        pq.put(("prog", len(buf)))
    return bytes(buf)


def fetch_bytes(url):
    last = None
    for name, ctx in make_ssl_contexts():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "cp-gui"})
            with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
                q.put(f"連線成功（{name}）")
                return read_with_progress(r)
        except urllib.error.URLError as e:
            last = e
            if isinstance(getattr(e, "reason", None), ssl.SSLError):
                q.put(f"{name} 驗證失敗，嘗試下一種…")
                continue
            raise
    raise last


def safe_extract(z, d):
    base = Path(d).resolve()
    for info in z.infolist():
        if info.is_dir():
            continue
        dest = (base / info.filename).resolve()
        if base not in dest.parents:
            raise RuntimeError(f"不安全的路徑：{info.filename}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".new")
        tmp.write_bytes(z.read(info))
        for i in range(5):
            try:
                os.replace(tmp, dest)
                break
            except PermissionError:
                old = dest.with_name(dest.name + ".old")
                try:
                    if old.exists(): old.unlink()
                    dest.rename(old)
                    os.replace(tmp, dest)
                    q.put(f"{dest.name} 被占用，舊檔已改名為 {old.name}")
                    break
                except OSError:
                    if i == 4:
                        tmp.unlink(missing_ok=True)
                        raise PermissionError(
                            f"{dest.name} 被占用，請關閉正在執行的 chatplayer 或暫停防毒掃描後重試")
                    time.sleep(1)


def download_exe():
    d = filedialog.askdirectory(title="選擇解壓目錄", initialdir=V["dl_dir"].get() or None)
    if not d: return
    V["dl_dir"].set(d)
    b_dl.configure(state="disabled")
    pq.put(("start", 0, "連線中…"))

    def work():
        try:
            q.put("下載中: " + ZIP_URL)
            data = fetch_bytes(ZIP_URL)
            pq.put(("text", "解壓縮中…"))
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                safe_extract(z, d)
                names = z.namelist()
            exe = next((Path(d) / n for n in names if n.lower().endswith(".exe")), None)
            if exe:
                ui(lambda p=str(exe): V["exe"].set(p))
                q.put(f"完成: {exe}")
                try:
                    r = subprocess.run([str(exe), "-version"], capture_output=True,
                                       timeout=10, creationflags=NOWIN)
                    q.put((r.stdout or r.stderr).decode("utf-8", "replace").strip())
                except Exception as e:
                    q.put(f"已下載完成，但執行 -version 失敗: {e}")
            else:
                q.put("zip 內找不到 exe: " + ", ".join(names))
        except Exception as e:
            q.put(f"下載失敗: {e}")
            q.put("可改為手動下載：https://github.com/ting1322/chat-player/releases/latest")
        finally:
            pq.put(("end",))
    threading.Thread(target=work, daemon=True).start()


def show_version():
    exe = V["exe"].get()
    if not Path(exe).is_file(): return messagebox.showerror("錯誤", "請先選擇主程式")
    b_ver.configure(state="disabled")

    def work():
        try:
            r = subprocess.run([exe, "-version"], capture_output=True, timeout=10, creationflags=NOWIN)
            q.put((r.stdout or r.stderr).decode("utf-8", "replace").strip())
        except Exception as e:
            q.put(f"執行失敗: {e}")
        finally:
            ui(lambda: b_ver.configure(state="normal"))
    threading.Thread(target=work, daemon=True).start()


def ver_key(v):
    """20261130v3 -> (20261130, 3)；20261130 視為 v1"""
    m = re.match(r"(\d{8})(?:v(\d+))?", v or "")
    return (int(m.group(1)), int(m.group(2) or 1)) if m else (0, 0)


def fetch_json(url):
    last = None
    for name, ctx in make_ssl_contexts():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "cp-gui", "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.URLError as e:
            last = e
            if isinstance(getattr(e, "reason", None), ssl.SSLError):
                continue
            raise
    raise last


def gui_busy():
    """有轉換／抓取／修復等工作在執行（set_busy 會停用這些按鈕），或主程式正在下載"""
    return str(btn_fetch["state"]) == "disabled" or str(b_dl["state"]) == "disabled"


def check_gui_update():
    """檢查 GitHub 最新發布；版本比較用發布說明裡的「程式內版本 YYYYMMDD[vN]」"""
    b_gui.configure(state="disabled")
    q.put(f"檢查本程式更新（目前 {VERSION}）…")

    def work():
        try:
            rel = fetch_json(GUI_API)
            body = rel.get("body") or ""
            m = re.search(r"程式內版本\s*([0-9]{8}(?:v\d+)?)", body)
            latest = m.group(1) if m else ""
            tag = rel.get("tag_name", "")
            asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")), None)
            if not latest:
                q.put(f"最新發布 {tag} 沒有標示程式內版本，無法比較；可到發布頁確認：{GUI_RELEASES}")
                return
            if ver_key(latest) <= ver_key(VERSION):
                q.put(f"已是最新版（{VERSION}；GitHub 最新 {tag} = {latest}）")
                return
            q.put(f"有新版：{tag}（程式內版本 {latest}）")
            notes = re.sub(r"\n{3,}", "\n\n", body.replace("\r", "")).strip()
            notes = notes if len(notes) <= 900 else notes[:900] + "…"
            ui(lambda: ask_gui_update(tag, latest, asset, notes))
        except Exception as e:
            q.put(f"檢查更新失敗: {e}（可到發布頁手動下載：{GUI_RELEASES}）")
        finally:
            ui(lambda: b_gui.configure(state="normal"))
    threading.Thread(target=work, daemon=True).start()


def ask_gui_update(tag, latest, asset, notes):
    head = f"目前版本：{VERSION}\n最新版本：{latest}（{tag}）\n\n{notes}\n\n"
    if not getattr(sys, "frozen", False):
        if messagebox.askyesno("有新版", head + "目前是直接執行 gui.py，無法自動更新。要開啟發布頁嗎？"):
            webbrowser.open(GUI_RELEASES)
        return
    if not asset:
        if messagebox.askyesno("有新版", head + "發布中找不到 zip，要開啟發布頁手動下載嗎？"):
            webbrowser.open(GUI_RELEASES)
        return
    if gui_busy():
        return messagebox.showinfo("有新版", head + "目前有工作正在執行，請完成後再按「檢查更新」。")
    if messagebox.askyesno("有新版", head + "要下載並更新嗎？\n下載完成後本程式會關閉，換成新版後自動重新開啟。"):
        download_gui_update(asset)


def download_gui_update(asset):
    target = Path(sys.executable)
    new = target.with_name(target.stem + ".new")
    url = asset["browser_download_url"]
    b_gui.configure(state="disabled")
    pq.put(("start", 0, "連線中…"))

    def work():
        ok = False
        try:
            q.put("下載中: " + url)
            data = fetch_bytes(url)
            pq.put(("text", "解壓縮中…"))
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                exes = [n for n in z.namelist() if n.lower().endswith(".exe")]
                if not exes:
                    raise RuntimeError("zip 內找不到 exe：" + ", ".join(z.namelist()))
                blob = z.read(exes[0])
            if blob[:2] != b"MZ" or len(blob) < 1_000_000:
                raise RuntimeError("下載的 exe 內容不正確")
            new.write_bytes(blob)
            helper = Path(tempfile.gettempdir()) / f"{HELPER_PREFIX}{os.getpid()}.exe"
            shutil.copyfile(target, helper)  # 用目前版本當更新小幫手，不依賴新版的程式碼
            ok = True
            q.put("下載完成，關閉本程式並更新…")
            ui(lambda: launch_update(helper, target, new))
        except Exception as e:
            q.put(f"更新失敗: {e}（可到發布頁手動下載：{GUI_RELEASES}）")
            try: new.unlink()
            except OSError: pass
        finally:
            pq.put(("end",))
            if not ok:
                ui(lambda: b_gui.configure(state="normal"))
    threading.Thread(target=work, daemon=True).start()


def launch_update(helper, target, new):
    try:
        subprocess.Popen([str(helper), UPDATE_ARG, str(target), str(new), str(os.getpid())],
                         close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    except OSError as e:
        b_gui.configure(state="normal")
        return messagebox.showerror("更新失敗", f"無法啟動更新程式：{e}\n新版已下載為 {new}")
    on_close()


# ====================================================================
# YouTube 備援：在 htm 的 <video> 後面插入一段腳本，
# 本機影片載入失敗（或純聊天室模式）時改用 YouTube 嵌入播放器，
# 並把 video1 的 currentTime / paused 接到 YouTube 播放器，原本的聊天室同步照常運作。
# 以 begin/end 標記包住，重複修復時會整段替換，不會疊加。
# ====================================================================
YT_BEGIN = "<!--cpgui-yt:begin-->"
YT_END = "<!--cpgui-yt:end-->"
YT_RE = re.compile(re.escape(YT_BEGIN) + r".*?" + re.escape(YT_END), re.S)
YT_TEMPLATE = r"""
<style>
#cp-yt{display:inline-block;width:70%;aspect-ratio:16/9;vertical-align:top;position:relative;background:#000}
#cp-yt.cp-vertical{width:auto;height:calc(100vh - 24px);aspect-ratio:9/16;max-width:70%;margin:0 2em}
#cp-yt iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
#cp-yt-msg{position:absolute;inset:0;display:none;flex-direction:column;align-items:center;justify-content:center;gap:12px;padding:1em;color:#eee;background:rgba(0,0,0,.88);text-align:center}
#cp-yt-msg button,#cp-yt-bar button{cursor:pointer}
#cp-yt-bar{margin:4px 0;font-size:small;opacity:.85}
#cp-yt-bar .cp-warn{color:#e8a33d;margin-left:.5em}
/* chat-player 1.2.0 內建滿版（html.fullpage，聊天室寬度 --chat-width） */
html.fullpage #cp-yt{position:fixed!important;top:0!important;left:0!important;width:calc(100vw - var(--chat-width,0px))!important;
  height:100vh!important;max-width:none!important;max-height:none!important;margin:0!important;aspect-ratio:auto!important;z-index:10}
html.fullpage #cp-yt-bar{position:fixed;top:6px;left:6px;z-index:11;max-width:calc(100vw - var(--chat-width,0px) - 24px);
  margin:0;padding:3px 8px;border-radius:4px;background:rgba(0,0,0,.6);color:#eee;opacity:.6}
html.fullpage #cp-yt-bar:hover{opacity:1}
</style>
<script>
(function () {
  var CFG = __CFG__;
  var v = document.getElementById('video1');
  if (!v || !CFG.id) return;
  var started = false, P = null, T = 0, failed = false, holder = null, msg = null, warn = null;
  function ytUrl(t) {
    t = Math.floor(t || 0);
    return 'https://www.youtube.com/watch?v=' + CFG.id + (t > 0 ? '&t=' + t + 's' : '');
  }
  function openYT(t) { window.open(ytUrl(t), '_blank', 'noopener'); }
  function now() {
    if (!failed && P && P.getCurrentTime) { try { return P.getCurrentTime() || 0; } catch (e) {} }
    return T;
  }
  function fireSeeked() {
    setTimeout(function () {
      try { if (typeof v.onseeked === 'function') v.onseeked(new Event('seeked')); } catch (e) {}
    }, 300);
  }
  function btn(text, fn) {
    var b = document.createElement('button');
    b.type = 'button'; b.textContent = text; b.onclick = fn;
    return b;
  }
  function showFail(text) {  // 嵌入失敗：蓋住播放器，提供 YouTube 連結
    failed = true;
    msg.querySelector('.cp-t').textContent = text;
    msg.style.display = 'flex';
  }
  function showWarn(text) {  // 播放器可能還能播，只是無法連動
    failed = true;
    warn.textContent = text;
  }
  function start() {
    if (started) return;
    if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', start); return; }
    started = true;
    try { v.pause(); } catch (e) {}
    holder = document.createElement('div'); holder.id = 'cp-yt';
    msg = document.createElement('div'); msg.id = 'cp-yt-msg';
    var t = document.createElement('div'); t.className = 'cp-t'; msg.appendChild(t);
    msg.appendChild(btn('在 YouTube 開啟目前時間點', function () { openYT(now()); }));
    var note = document.createElement('div');
    note.style.fontSize = 'small';
    note.textContent = '聊天室仍可使用；點聊天室的時間會在 YouTube 開啟該時間點';
    msg.appendChild(note);
    var f = document.createElement('iframe');
    f.setAttribute('allow', 'autoplay; encrypted-media; picture-in-picture; fullscreen');
    f.setAttribute('allowfullscreen', '');
    f.setAttribute('referrerpolicy', 'strict-origin-when-cross-origin');
    f.src = 'https://www.youtube.com/embed/' + CFG.id + '?enablejsapi=1&playsinline=1&rel=0';
    holder.appendChild(f); holder.appendChild(msg);
    v.parentNode.insertBefore(holder, v);
    v.style.display = 'none';
    var bar = document.createElement('div'); bar.id = 'cp-yt-bar';
    bar.appendChild(document.createTextNode(
      (CFG.force ? '純聊天室模式' : '找不到本機影片') + '，改用 YouTube 播放（' + CFG.id + '） '));
    bar.appendChild(btn('在 YouTube 開啟目前時間點', function () { openYT(now()); }));
    if (CFG.vertical) holder.classList.add('cp-vertical');
    bar.appendChild(document.createTextNode(' '));
    bar.appendChild(btn('切換直式／橫式', function () {
      holder.classList.toggle('cp-vertical');
      v.dispatchEvent(new Event('resize'));
    }));
    warn = document.createElement('span'); warn.className = 'cp-warn'; bar.appendChild(warn);
    var main = document.getElementById('main');
    if (main && main.parentNode) main.parentNode.insertBefore(bar, main.nextSibling);
    Object.defineProperty(v, 'currentTime', { configurable: true, get: now, set: function (x) {
      T = +x || 0;
      if (failed) openYT(T);
      else if (P && P.seekTo) { try { P.seekTo(T, true); } catch (e) {} }
      fireSeeked();
    }});
    Object.defineProperty(v, 'paused', { configurable: true, get: function () {
      if (failed || !P || !P.getPlayerState) return true;
      try { return P.getPlayerState() !== 1; } catch (e) { return true; }
    }});
    v.getClientRects = function () { return holder.getClientRects(); };
    v.getBoundingClientRect = function () { return holder.getBoundingClientRect(); };
    setTimeout(function () { v.dispatchEvent(new Event('resize')); }, 50);
    var timer = setTimeout(function () {
      if (!P) showWarn('無法與 YouTube 播放器連動，聊天室不會自動捲動');
    }, 15000);
    function make() {
      var p = new YT.Player(f, { events: {
        onReady: function () { P = p; clearTimeout(timer); },
        onError: function (e) { clearTimeout(timer); showFail('YouTube 嵌入失敗（錯誤 ' + e.data + '）'); }
      }});
    }
    if (window.YT && YT.Player) make();
    else {
      var prev = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = function () { if (prev) prev(); make(); };
      var s = document.createElement('script');
      s.src = 'https://www.youtube.com/iframe_api';
      s.onerror = function () { clearTimeout(timer); showFail('無法載入 YouTube 播放器（可能未連網）'); };
      document.head.appendChild(s);
    }
    var last = 0;  // 暫停中拖動 YouTube 時間軸時也同步聊天室
    setInterval(function () {
      var c = now();
      if (v.paused && Math.abs(c - last) > 1) fireSeeked();
      last = c;
    }, 700);
  }
  if (CFG.force) { start(); return; }
  var src = v.querySelector('source');
  if (src) src.addEventListener('error', start);
  v.addEventListener('error', start);
  // 剛解析完 <video> 時 networkState 會短暫是 NO_SOURCE（尚在選擇來源），所以只做延遲檢查
  function check() { if (v.error || (v.networkState === 3 && v.readyState === 0)) start(); }
  setTimeout(check, 3000);
})();
</script>
"""


def is_cp_htm(html):
    return ("id='video1'" in html or 'id="video1"' in html) and "live-chat-json-text" in html


def yt_block_cfg(html):
    """讀取既有備援區塊的設定（沒有則回傳 None）"""
    m = YT_RE.search(html)
    if not m:
        return None
    c = re.search(r"var CFG = (\{.*?\});", m.group(0))
    try:
        return json.loads(c.group(1)) if c else {}
    except ValueError:
        return {}


VERTICAL_RE = re.compile(r"shorts|縦型|縱型|直式|直立|縦配信|vertical", re.I)


def guess_vertical(*names):
    """YouTube 嵌入時無法得知影片比例，依標題／檔名猜測是否為直式（頁面上可再手動切換）"""
    return any(VERTICAL_RE.search(str(n or "")) for n in names)


def inject_yt(html, vid, force=False, vertical=None):
    old = yt_block_cfg(html) or {}
    if vertical is None:
        vertical = bool(old.get("vertical"))
    cfg = json.dumps({"id": vid, "force": force, "vertical": bool(vertical)})
    block = YT_BEGIN + YT_TEMPLATE.replace("__CFG__", cfg) + YT_END
    return put_block(html, YT_RE, block)


def put_block(html, rx, block):
    """已有區塊就原地替換（位置不變、重複執行結果相同），否則插在 </video> 之後"""
    if rx.search(html):
        return rx.sub(lambda m: block, html, count=1)
    i = html.find("</video>")
    if i < 0:
        raise ValueError("找不到 <video> 標籤")
    i += len("</video>")
    return html[:i] + block + html[i:]


# ====================================================================
# 顯示修正（與 YouTube 備援分開，沒有影片 ID 也能套用）
# 1. 直式影片：chat-player 只在開頁 0.5 秒時判斷一次，影片尺寸還沒載入（Firefox 常見）就會照橫式 70% 寬，
#    變得比螢幕高很多；判斷到時又限制在 80% 高並加大量留白（Chrome 看起來偏小）。
#    改為等 loadedmetadata 取得真正尺寸後，用 class + !important 讓影片高度貼齊視窗。
# 2. 會員徽章：v1.1.1 的 css 規則沒有作用，徽章會照圖片原尺寸顯示，固定成 1rem。
# 3. 滿版（參考 yt-enhancer）：影片填滿視窗左側並置中，聊天室固定右側（20%、300～600px，可拖曳），
#    F2 切換滿版／一般、H 顯示／隱藏聊天室；選擇記在瀏覽器 localStorage。
# ====================================================================
FIX_BEGIN = "<!--cpgui-fix:begin-->"
FIX_END = "<!--cpgui-fix:end-->"
FIX_RE = re.compile(re.escape(FIX_BEGIN) + r".*?" + re.escape(FIX_END), re.S)
FIX_BLOCK = FIX_BEGIN + r"""
<style>
#video1.cp-vertical{width:auto!important;height:calc(100vh - 24px)!important;max-width:70%;padding:0 2em!important;box-sizing:border-box}
.c_badges img{width:1rem;height:auto;vertical-align:middle}
img.emoji{height:auto}
/* 一般顯示：影片與聊天室整組置中 */
html:not(.cp-fp) #main{text-align:center}
html:not(.cp-fp) #main > #live-chat{text-align:left}
/* ===== 滿版（參考 yt-enhancer）：影片填滿左側並置中，聊天室固定在右側 ===== */
html.cp-fp,html.cp-fp body{overflow:hidden!important}
html.cp-fp body{margin:0!important}
html.cp-fp #video1,html.cp-fp #cp-yt{position:fixed!important;top:0!important;left:0!important;
  width:calc(100vw - var(--cp-chat-w,0px))!important;height:100vh!important;max-width:none!important;max-height:none!important;
  margin:0!important;padding:0!important;aspect-ratio:auto!important;object-fit:contain;background:#000;z-index:10}
#cp-side{display:none}
html.cp-fp #cp-side{position:fixed;top:0;right:0;width:var(--cp-chat-w,360px);height:100vh;display:flex;flex-direction:column;
  box-sizing:border-box;background:var(--background,#fff);z-index:10}
html.cp-fp.cp-nochat #cp-side{display:none}
html.cp-fp #live-chat{flex:1 1 auto;min-height:0;height:auto!important;width:auto!important;display:block;margin:0;box-sizing:border-box}
html.cp-fp #timestamp{flex:0 1 auto;max-height:30vh;overflow:auto;padding:4px 8px!important;display:block}
html.cp-fp #timestamp:empty{display:none}
html.cp-fp #cp-side #option,html.cp-fp #cp-ctrl{flex:0 0 auto;padding:4px 8px!important;display:block}
html.cp-fp #cp-yt-bar{position:fixed;top:6px;left:6px;z-index:11;max-width:calc(100vw - var(--cp-chat-w,0px) - 24px);
  margin:0;padding:3px 8px;border-radius:4px;background:rgba(0,0,0,.6);color:#eee;opacity:.6}
html.cp-fp #cp-yt-bar:hover{opacity:1}
#cp-resizer{display:none;position:fixed;top:0;bottom:0;right:calc(var(--cp-chat-w,360px) - 3px);width:6px;cursor:col-resize;z-index:12}
html.cp-fp:not(.cp-nochat) #cp-resizer{display:block}
#cp-resizer:hover,#cp-resizer.dragging{background:rgba(128,128,128,.45)}
#cp-drag-overlay{position:fixed;inset:0;z-index:13;cursor:col-resize}
#cp-showchat{display:none;position:fixed;top:6px;right:6px;z-index:12;opacity:.6}
html.cp-fp.cp-nochat #cp-showchat{display:block}
#cp-showchat:hover{opacity:1}
</style>
<script>
(function () {
  var v = document.getElementById('video1');
  if (!v) return;
  var root = document.documentElement;
  // 直式影片（一般顯示時）：等影片尺寸載入後再判斷
  function vert() {
    if (v.videoWidth && v.videoHeight > v.videoWidth) {
      v.classList.add('cp-vertical');
      setTimeout(function () { v.dispatchEvent(new Event('resize')); }, 0);
    }
  }
  v.addEventListener('loadedmetadata', vert);
  if (v.readyState >= 1) vert();

  // ===== 滿版 =====
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, x) { try { localStorage.setItem(k, x); } catch (e) {} }
  var fp = lsGet('cpgui-fp') !== '0', chatHidden = false;
  var chat, side, ctrl, resizer, showBtn, btnFp, btnChat, homes = [];

  // 聊天室寬度 = 視窗寬度 × 比例（預設 20%），限制在 300～600px，且不超過視窗 70%
  function chatW(ratio) {
    var r = ratio || parseFloat(lsGet('cpgui-chat-ratio')) || 20;
    var w = Math.min(Math.max(Math.round(innerWidth * r / 100), 300), 600);
    return Math.min(w, Math.round(innerWidth * 0.7));
  }
  function fire() {
    window.dispatchEvent(new Event('resize'));
    v.dispatchEvent(new Event('resize'));
  }
  function apply() {
    root.classList.toggle('cp-fp', fp);
    root.classList.toggle('cp-nochat', fp && chatHidden);
    root.style.setProperty('--cp-chat-w', (fp && !chatHidden ? chatW() : 0) + 'px');
    var nodes = [chat, document.getElementById('timestamp'), ctrl];
    if (fp) {
      nodes.forEach(function (n) { if (n && n.parentNode !== side) side.appendChild(n); });
      window.scrollTo(0, 0);
    } else {
      for (var i = homes.length - 1; i >= 0; i--) {  // 依原本位置放回
        var h = homes[i];
        if (h.node.parentNode === side) h.parent.insertBefore(h.node, h.next && h.next.parentNode === h.parent ? h.next : null);
      }
    }
    btnFp.textContent = fp ? '一般顯示 (F2)' : '滿版顯示 (F2)';
    btnChat.style.display = fp ? '' : 'none';
    fire();
    setTimeout(fire, 300);
  }
  function toggleFp() { fp = !fp; lsSet('cpgui-fp', fp ? '1' : '0'); apply(); }
  function toggleChat() { if (fp) { chatHidden = !chatHidden; apply(); } }
  function btn(text, fn) {
    var b = document.createElement('button');
    b.type = 'button'; b.textContent = text; b.onclick = fn;
    b.style.marginLeft = '4px';
    return b;
  }
  function setup() {
    chat = document.getElementById('live-chat');
    if (!chat) return;
    ctrl = document.getElementById('option');
    if (!ctrl) {  // 很舊的版本沒有選項區
      ctrl = document.createElement('div'); ctrl.id = 'cp-ctrl';
      var main = document.getElementById('main') || chat.parentNode;
      main.parentNode.insertBefore(ctrl, main.nextSibling);
    }
    [chat, document.getElementById('timestamp'), ctrl].forEach(function (n) {
      if (n) homes.push({ node: n, parent: n.parentNode, next: n.nextSibling });
    });
    btnFp = btn('', toggleFp); btnChat = btn('隱藏聊天室 (H)', toggleChat);
    ctrl.appendChild(btnFp); ctrl.appendChild(btnChat);
    side = document.createElement('div'); side.id = 'cp-side';
    document.body.appendChild(side);
    showBtn = btn('顯示聊天室 (H)', toggleChat); showBtn.id = 'cp-showchat';
    document.body.appendChild(showBtn);
    resizer = document.createElement('div'); resizer.id = 'cp-resizer'; resizer.title = '拖曳調整聊天室寬度';
    document.body.appendChild(resizer);
    resizer.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      var ov = document.createElement('div'); ov.id = 'cp-drag-overlay';  // 避免 YouTube iframe 吃掉滑鼠事件
      document.body.appendChild(ov);
      resizer.classList.add('dragging');
      var w = chatW();
      function move(ev) {
        w = Math.round(Math.min(Math.max(innerWidth - ev.clientX, 300), Math.min(600, innerWidth * 0.7)));
        root.style.setProperty('--cp-chat-w', w + 'px');
      }
      function up() {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        ov.remove(); resizer.classList.remove('dragging');
        lsSet('cpgui-chat-ratio', String(Math.round(w / innerWidth * 1000) / 10));  // 換算成比例記住
        apply();
      }
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
    });
    document.addEventListener('keydown', function (e) {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      var t = e.target && e.target.tagName;
      if (t === 'INPUT' || t === 'TEXTAREA') return;
      if (e.key === 'F2') { e.preventDefault(); toggleFp(); }
      else if (e.code === 'KeyH') { toggleChat(); }
    });
    window.addEventListener('resize', function () {
      if (fp && !chatHidden && !resizer.classList.contains('dragging'))
        root.style.setProperty('--cp-chat-w', chatW() + 'px');
    });
    apply();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup);
  else setup();
})();
</script>
""" + FIX_END


def has_native_display(html):
    """chat-player 1.2.0 起已內建滿版、置中、會員徽章大小、直式影片大小（選項區有滿版按鈕）"""
    return 'id="option-fullpage"' in html


def inject_fix(html):
    if has_native_display(html):
        # 已內建：不加，並移除先前加過的顯示修正（兩套滿版同時運作會衝突，F2 後聊天室會消失）
        return FIX_RE.sub("", html)
    return put_block(html, FIX_RE, FIX_BLOCK)


def id_from_htm(p, html):
    c = yt_block_cfg(html)
    if c and c.get("id"):
        return c["id"]
    m = re.search(r"<title>(.*?)</title>", html, re.S)
    if m:
        t = re.sub(r"\s*-\s*(Local|YouTube)\s*$", "", m.group(1).strip())
        vid = extract_id(Path(t).stem if t.lower().endswith(VIDEO_EXT) else t)
        if vid:
            return vid
    stem = Path(p).stem
    if stem.lower().endswith(VIDEO_EXT):
        stem = Path(stem).stem
    return extract_id(stem) or id_from_chat(html)


def vid_for_new_htm(video_stem, htm):
    """產生 htm 後要加 YouTube 備援用的 ID：先看檔名，判斷不出來再從 htm 內嵌的聊天室取"""
    vid = extract_id(video_stem)
    if not vid:
        try:
            vid = id_from_chat(read_text(htm))
        except OSError:
            vid = None
    return vid


def read_text(p):
    return Path(p).read_text("utf-8", errors="surrogateescape")


def write_text_atomic(p, text):
    p = Path(p)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, "utf-8", errors="surrogateescape")
    os.replace(tmp, p)


def backup_htm(p):
    """備份到 htm 同路徑的「htm備份」子資料夾；已有備份就不覆蓋（保留最原始的版本）"""
    p = Path(p)
    d = p.parent / BACKUP_DIR
    b = d / p.name
    if b.exists():
        return False
    d.mkdir(exist_ok=True)
    shutil.copy2(p, b)
    return True


# ====================================================================
# 圖片修復
# chat-player 把圖片存成 images/emoji-<blake2b-160(原網址)>.<副檔名>，
# htm 內只剩本機路徑，要重抓必須從原始 .live_chat.json 算雜湊對回網址。
# 當初下載失敗的圖片則仍是線上網址，可直接重抓。
# ====================================================================
PRE_RE = re.compile(r'(<pre id="live-chat-json-text">)(.*?)(</pre>)', re.S)
CAT_NAME = {"badge": "會員徽章", "member_emoji": "會員貼圖", "emoji": "表情符號", "sticker": "超級貼圖",
            "removed": "已移除貼圖"}
IMG_EXTS = (".png", ".webp", ".svg", ".jpg", ".gif", ".bmp")


def url_hash_name(url):
    return "emoji-" + hashlib.blake2b(url.encode("utf-8"), digest_size=20).hexdigest()


def is_remote(u):
    return u.startswith(("http://", "https://", "//"))


def iter_images(obj):
    """列出聊天室訊息中會顯示的圖片：[(thumbnail dict, 類別, 識別鍵, 名稱)]"""
    out = []

    def add(thumbs, cat, ident, label):
        for t in thumbs if isinstance(thumbs, list) else []:
            if isinstance(t, dict) and isinstance(t.get("url"), str):
                out.append((t, cat, ident or t["url"], label))

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "authorBadges" and isinstance(v, list):
                    for b in v:
                        r = b.get("liveChatAuthorBadgeRenderer") if isinstance(b, dict) else None
                        if isinstance(r, dict) and isinstance(r.get("customThumbnail"), dict):
                            label = r.get("tooltip") or ""
                            add(r["customThumbnail"].get("thumbnails"), "badge",
                                "badge:" + label if label else "", label or "會員徽章")
                elif k == "emoji" and isinstance(v, dict):
                    cat = "member_emoji" if v.get("isCustomEmoji") else "emoji"
                    eid = v.get("emojiId") or ""
                    sc = (v.get("shortcuts") or [""])[0]
                    add((v.get("image") or {}).get("thumbnails"), cat,
                        "emoji:" + eid if eid else "", sc or eid)
                elif k == "sticker" and isinstance(v, dict):
                    label = (((v.get("accessibility") or {}).get("accessibilityData") or {})
                             .get("label") or "")
                    add(v.get("thumbnails"), "sticker", "sticker:" + label if label else "", label or "超級貼圖")
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(obj)
    return out


def channel_of(objs):
    """由會員貼圖 ID（UCxxxx/yyyy）推測頻道；用來區分各頻道名稱相同的會員徽章"""
    cnt = {}
    for o in objs:
        for t, cat, ident, label in iter_images(o):
            m = re.match(r"emoji:(UC[\w-]{22})/", ident) if cat == "member_emoji" else None
            if m:
                cnt[m.group(1)] = cnt.get(m.group(1), 0) + 1
    return max(cnt, key=cnt.get) if cnt else ""


def chan_ident(cat, ident, label, chan):
    if cat == "badge" and chan and ident.startswith("badge:"):
        return f"badge:{chan}:{label}"
    return ident


def dump_line(obj):
    # 與 chat-player（Go json.Marshal）相同：< > & 轉義，避免破壞 <pre>
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


class ChatLines:
    """htm 內嵌的聊天室 json（每行一筆），可修改後寫回"""

    def __init__(self, html):
        self.m = PRE_RE.search(html)
        if not self.m:
            raise ValueError("找不到內嵌的聊天室資料")
        self.html = html
        self.lines = self.m.group(2).split("\n")
        self.objs = {}
        for i, line in enumerate(self.lines):
            s = line.strip()
            if len(s) < 10:
                continue
            try:
                self.objs[i] = json.loads(s)
            except ValueError:
                pass
        self.dirty = set()
        self.chan = channel_of(self.objs.values())

    def images(self):
        for i, o in self.objs.items():
            for t, cat, ident, label in iter_images(o):
                yield i, t, cat, chan_ident(cat, ident, label, self.chan), label

    def set_url(self, i, thumb, url):
        if thumb["url"] != url:
            thumb["url"] = url
            self.dirty.add(i)

    def render(self):
        if not self.dirty:
            return self.html
        lines = list(self.lines)
        for i in self.dirty:
            old = lines[i]
            lines[i] = old[:len(old) - len(old.lstrip())] + dump_line(self.objs[i])
        m = self.m
        return self.html[:m.start(2)] + "\n".join(lines) + self.html[m.end(2):]


def detect_ext(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return ".webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n": return ".png"
    if data[:4] == b"GIF8": return ".gif"
    if data[:3] == b"\xff\xd8\xff": return ".jpg"
    if data[:2] == b"BM": return ".bmp"
    head = data[:4096].lower()
    if b"<html" in head or b"<!doctype html" in head:
        return None  # chat-player 會把 404 錯誤網頁存成 .png
    if b"<svg" in head:
        return ".svg"
    return None


_valid_cache = {}


def is_valid_image(p):
    """檔案存在且內容真的是圖片（不是 404 網頁或空檔）"""
    key = str(p)
    if key not in _valid_cache:
        try:
            with open(p, "rb") as f:
                _valid_cache[key] = detect_ext(f.read(4096)) is not None
        except OSError:
            _valid_cache[key] = False
    return _valid_cache[key]


def fetch_image(url):
    if url.startswith("//"):
        url = "https:" + url
    for _, ctx in make_ssl_contexts():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cp-gui"})
            with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                data = r.read()
            return data if detect_ext(data) else None
        except urllib.error.HTTPError:
            return None  # 404 等：圖片已不存在
        except urllib.error.URLError as e:
            if isinstance(getattr(e, "reason", None), ssl.SSLError):
                continue
            return None
        except Exception:
            return None
    return None


def find_variant(path):
    """與 chat-player 相同：同檔名不同副檔名也算存在"""
    path = Path(path)
    if path.is_file():
        return path
    for ext in IMG_EXTS:
        p = path.with_suffix(ext)
        if p.is_file():
            return p
    return None


def rel_url(htm_dir, p):
    return Path(os.path.relpath(p, htm_dir)).as_posix()


def json_for_htm(p, manual=None):
    if manual:
        return Path(manual) if Path(manual).is_file() else None
    p = Path(p)
    base = p.parent / p.stem  # xxx.mp4.htm -> xxx.mp4；xxx.htm -> xxx
    if not base.name.lower().endswith(VIDEO_EXT):
        base = base.with_name(base.name + ".htm")
    j, _ = find_json(base, True)
    return j


_url_map_cache = {}


def url_map_from_json(jp):
    """原始 json：雜湊檔名 -> 原網址"""
    key = str(jp)
    if key not in _url_map_cache:
        m = {}
        with open(jp, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if len(s) < 10:
                    continue
                try:
                    o = json.loads(s)
                except ValueError:
                    continue
                for t, *_ in iter_images(o):
                    u = t["url"]
                    if is_remote(u):
                        m[url_hash_name(u)] = u
        _url_map_cache[key] = m
    return _url_map_cache[key]


class Downloader:
    def __init__(self):
        self.cache = {}

    def get_many(self, urls):
        todo = [u for u in set(urls) if u not in self.cache]
        if todo:
            with ThreadPoolExecutor(8) as ex:
                for u, data in zip(todo, ex.map(fetch_image, todo)):
                    self.cache[u] = data
        return {u: self.cache[u] for u in urls}


TARGET_PX = {"badge": 32, "member_emoji": 48, "emoji": 48, "sticker": 192}  # 約為 2 倍顯示尺寸，高解析度螢幕也清楚
_pil_warned = []


def shrink_image(data, cat):
    """手動指定或其他來源補的圖若太大，縮到 YouTube 原本的尺寸（需要 Pillow；動圖與 svg 不處理）"""
    limit, ext = TARGET_PX.get(cat), detect_ext(data)
    if not limit or ext in (None, ".svg"):
        return data
    try:
        from PIL import Image
    except ImportError:
        if not _pil_warned:
            _pil_warned.append(1); q.put("未安裝 Pillow，補上的圖片不會自動縮小（顯示大小仍由修正後的 css 控制）")
        return data
    try:
        im = Image.open(io.BytesIO(data))
        if getattr(im, "is_animated", False) or max(im.size) <= limit:
            return data
        im.thumbnail((limit, limit), Image.LANCZOS)
        fmt = {".webp": "WEBP", ".jpg": "JPEG"}.get(ext, "PNG")
        if fmt == "JPEG" and im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        out = io.BytesIO()
        im.save(out, fmt, **({"lossless": True} if fmt == "WEBP" else {}))
        return out.getvalue()
    except Exception:
        return data


def thumb_size(t):
    """縮圖寬度：優先用 json 的 width，否則從網址的 =s32 / =w48 取得"""
    w = t.get("width")
    if isinstance(w, int):
        return w
    m = re.search(r"=[sw](\d+)", t.get("url", ""))
    return int(m.group(1)) if m else 0


class AltIndex:
    """補圖來源：從其他 htm 的正常圖片、其他 .live_chat.json 的網址，依 貼圖ID／徽章 找同一張圖"""

    def __init__(self, folder, recursive=False):
        self.folder, self.recursive = Path(folder), recursive
        self.files, self.urls = None, None
        self.done = {}

    def _sources(self):
        out = []
        if self.recursive:
            for dp, dns, fns in os.walk(self.folder):
                dns[:] = [d for d in dns if d not in (BACKUP_DIR, "images")]
                out += [Path(dp) / f for f in fns if f.endswith(LC) or f.lower().endswith(".htm")]
        else:
            out = [p for p in self.folder.iterdir() if p.is_file() and (p.name.endswith(LC) or p.name.lower().endswith(".htm"))]
        return sorted(out, key=lambda p: p.stat().st_mtime, reverse=True)  # 新的檔案網址較可能有效

    def _build(self):
        self.files, self.urls = {}, {}
        srcs = self._sources()
        q.put(f"建立補圖索引：{self.folder}（{len(srcs)} 個檔案）")
        for src in srcs:
            try:
                if src.name.endswith(LC):
                    with open(src, encoding="utf-8", errors="replace") as f:
                        lines = [x for x in f if '"isCustomEmoji"' in x or "customThumbnail" in x]
                    base = None
                else:
                    m = PRE_RE.search(read_text(src))
                    if not m:
                        continue
                    lines = [x for x in m.group(2).split("\n") if '"isCustomEmoji"' in x or "customThumbnail" in x]
                    base = src.parent
                objs = []
                for x in lines:
                    try: objs.append(json.loads(x.strip()))
                    except ValueError: pass
                chan = channel_of(objs)
                for o in objs:
                    for t, cat, ident, label in iter_images(o):
                        if cat not in ("member_emoji", "badge"):
                            continue
                        ident = chan_ident(cat, ident, label, chan)
                        u, size = t["url"], thumb_size(t)
                        if is_remote(u):
                            lst = self.urls.setdefault(ident, [])
                            if all(u != x for _, x in lst): lst.append((size, u))
                        elif base is not None and size > self.files.get(ident, (-1, None))[0]:
                            fp = base / u.replace("\\", "/")
                            if is_valid_image(fp): self.files[ident] = (size, fp)
            except OSError:
                continue

    def resolve(self, ident, dl):
        """找到則回傳圖片內容 bytes，否則 None"""
        if ident not in self.done:
            if self.files is None:
                self._build()
            data = None
            fp = self.files.get(ident, (0, None))[1]
            # 優先大尺寸：網址依尺寸由大到小，同尺寸保持新檔優先；每個貼圖最多試 6 個網址
            cands = [u for _, u in sorted(self.urls.get(ident, []), key=lambda x: -x[0])][:6]
            best_url = thumb_size({"url": cands[0]}) if cands else 0
            if fp and (self.files[ident][0] >= best_url or not cands):
                data = fp.read_bytes()
            if not data and cands:
                got = dl.get_many(cands)
                data = next((got[u] for u in cands if got.get(u)), None)
            if not data and fp:
                data = fp.read_bytes()
            self.done[ident] = data
        return self.done[ident]


def repair_images(htm, cl, src_json, dl, alts=()):
    """自動修復；回傳 (統計, 失敗群組 {ident: {...}})
    alts：補圖來源 AltIndex 清單，原網址抓不到時依序找同一張貼圖／徽章"""
    htm_dir = Path(htm).parent
    img_dir = htm_dir / "images"
    umap = url_map_from_json(src_json) if src_json else {}
    st = dict(ok=0, fixed=0, failed=0, corrupt=0, alt=0)
    plan = []      # (i, thumb, cat, ident, label, 動作, 參數)
    need_dl = set()
    for i, t, cat, ident, label in cl.images():
        u = t["url"]
        if is_remote(u):
            local = find_variant(img_dir / (url_hash_name(u) + ".png"))
            if local and is_valid_image(local):
                plan.append((i, t, cat, ident, label, "use", local))
            else:
                plan.append((i, t, cat, ident, label, "remote", u)); need_dl.add(u)
        else:
            ref = htm_dir / u.replace("\\", "/")
            if ref.is_file():
                if is_valid_image(ref):
                    st["ok"] += 1
                    continue
                st["corrupt"] += 1  # 檔案在，但內容是 404 網頁等
            alt = find_variant(ref)
            if alt and alt != ref and is_valid_image(alt):
                plan.append((i, t, cat, ident, label, "use", alt))
            elif umap.get(ref.stem):
                plan.append((i, t, cat, ident, label, "local", ref)); need_dl.add(umap[ref.stem])
            else:
                plan.append((i, t, cat, ident, label, "local", ref))
    got = dl.get_many(list(need_dl)) if need_dl else {}
    saved = {}
    fails = {}

    def alt_data(ident, cat):
        for a in alts:
            d = a.resolve(ident, dl)
            if d:
                return shrink_image(d, cat)
        return None

    for i, t, cat, ident, label, act, arg in plan:
        if act == "use":
            cl.set_url(i, t, rel_url(htm_dir, arg)); st["fixed"] += 1
            continue
        if act == "remote":
            data, by_alt = got.get(arg), False
            if not data:
                data, by_alt = alt_data(ident, cat), True
            if data:
                key = ("alt:" + ident) if by_alt else arg
                if key not in saved:
                    img_dir.mkdir(exist_ok=True)
                    stem = ("alt-" + hashlib.sha1(ident.encode("utf-8")).hexdigest()[:16]) if by_alt else url_hash_name(arg)
                    dest = img_dir / (stem + detect_ext(data))
                    dest.write_bytes(data)
                    saved[key] = dest
                cl.set_url(i, t, rel_url(htm_dir, saved[key]))
                st["fixed"] += 1; st["alt"] += by_alt
                continue
        elif act == "local":
            ref = arg
            data, by_alt = got.get(umap.get(ref.stem)), False
            if not data:
                data, by_alt = alt_data(ident, cat), True
            if data:
                if not is_valid_image(ref):
                    ref.parent.mkdir(parents=True, exist_ok=True)
                    ref.write_bytes(data)  # 沿用 htm 內的檔名（也修好共用此檔的其他 htm），瀏覽器會依內容判斷格式
                    _valid_cache[str(ref)] = True
                st["fixed"] += 1; st["alt"] += by_alt
                continue
        st["failed"] += 1
        g = fails.setdefault(ident, dict(cat=cat, label=label, count=0, first=None))
        g["count"] += 1
        ms = msg_time_ms(cl.objs.get(i))
        if ms is not None and (g["first"] is None or ms < g["first"]):
            g["first"] = ms
    return st, fails


REMOVED_IDENT = "removed:□"  # YouTube 已移除的會員貼圖：聊天室資料只剩文字「□」，沒有 ID 與網址


def find_removed_emoji(cl):
    """找出被 YouTube 換成「□」的貼圖（直播主刪除／替換會員貼圖後，重新下載的聊天室只剩 {"text": "□"}）。
    沒有任何可辨識資訊，無法自動或手動還原；回傳 (次數, 首次出現毫秒)"""
    count, first = 0, None

    def walk(o):
        nonlocal count
        n = 0
        if isinstance(o, dict):
            runs = o.get("runs")
            if isinstance(runs, list):
                n += sum(1 for r in runs if isinstance(r, dict) and r.get("text") == "□" and len(r) == 1)
            for v in o.values():
                n += walk(v)
        elif isinstance(o, list):
            for v in o:
                n += walk(v)
        return n
    for o in cl.objs.values():
        n = walk(o)
        if n:
            count += n
            ms = msg_time_ms(o)
            if ms is not None and (first is None or ms < first):
                first = ms
    return count, first


def msg_time_ms(o):
    """訊息在影片中的時間（毫秒）"""
    for h in ((o or {}).get("replayChatItemAction"), o):
        if isinstance(h, dict) and "videoOffsetTimeMsec" in h:
            try:
                return max(0, int(h["videoOffsetTimeMsec"]))
            except (TypeError, ValueError):
                return None
    return None


def fmt_ms(ms):
    if ms is None:
        return ""
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def video_name(htm):
    """htm 檔名去掉 .htm 與影片副檔名，作為顯示用的影片名稱"""
    n = Path(htm).name
    n = re.sub(r"\.html?$", "", n, flags=re.I)
    return re.sub(r"\.(mp4|webm)$", "", n, flags=re.I)


def apply_manual(htm, cl, chosen):
    """chosen: {ident: 圖片路徑}；複製到 images 並改寫所有對應的圖片網址"""
    htm_dir = Path(htm).parent
    img_dir = htm_dir / "images"
    dest_of = {}
    n = 0
    for i, t, cat, ident, label in cl.images():
        src = chosen.get(ident)
        if not src:
            continue
        if ident not in dest_of:
            img_dir.mkdir(exist_ok=True)
            data = shrink_image(Path(src).read_bytes(), cat)
            ext = detect_ext(data) or Path(src).suffix.lower()
            dest = img_dir / ("manual-" + hashlib.sha1(ident.encode("utf-8")).hexdigest()[:16] + ext)
            dest.write_bytes(data)
            dest_of[ident] = dest
        cl.set_url(i, t, rel_url(htm_dir, dest_of[ident]))
        n += 1
    return n


# ====================================================================
# 升級播放器：舊版 chat-player（v0.x～v1.1.0）的 htm 只有 js/css/版面是舊的，
# 資料位置（標題、<source>、時間軸 <pre>、聊天室 <pre>）各版都相同。
# 用目前的 chatplayer.exe 產生空白範本，再把舊檔的資料搬進去，
# 即可套用 v1.0.3～v1.1.1 的播放器修正（直式影片、取消自動捲動、會員禮物/寶石、配色按鈕、板手藍色）。
# ====================================================================
TPL_NAME = "CPGUITPL"
SRC_TAG_RE = re.compile(r"<source\b[^>]*>", re.S)
SET_RE = re.compile(r'(<pre id="setlist-json-text">)(.*?)(</pre>)', re.S)
TITLE_RE = re.compile(r"<title>.*?</title>", re.S)
OFF_RE = re.compile(r"<!--cpgui-offset:(-?\d+)-->")
RES_FILES = ("play-live-chat.js", "play-live-chat.js.map", "style.css")
THEMES = {"沿用原檔": "keep", "依瀏覽器": "auto", "強制深色": "dark"}


def make_template(exe, split, dark):
    """用 chatplayer.exe 產生空白範本 htm（與分離出的 js/css）"""
    with tempfile.TemporaryDirectory(prefix="cpgui_tpl_") as td:
        td = Path(td)
        video = td / (TPL_NAME + ".mp4")
        video.touch()
        (td / (TPL_NAME + LC)).write_text("", "utf-8")
        cmd = [exe, "-no-download-pic", "-out-dir", str(td), "-output", "tpl.htm"]
        if split: cmd.append("-split-res")
        if dark: cmd.append("-force-dark")
        cmd.append(str(video))
        r = subprocess.run(cmd, cwd=td, capture_output=True, timeout=60, creationflags=NOWIN)
        out = td / "tpl.htm"
        if r.returncode != 0 or not out.is_file():
            msg = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
            raise RuntimeError("產生範本失敗：" + msg[-300:])
        res = {n: (td / n).read_bytes() for n in RES_FILES if split and (td / n).is_file()}
        return read_text(out), res


def htm_is_split(html):
    return bool(re.search(r"<script\s+src=[\"']play-live-chat\.js[\"']", html))


def htm_is_dark(html, folder):
    """判斷原檔是否用 -force-dark 產生（深色 css 沒有淺色主題與 prefers-color-scheme）"""
    css = "\n".join(re.findall(r"<style>(.*?)</style>", YT_RE.sub("", html), re.S))
    if re.search(r"<link[^>]+href=[\"']style\.css[\"']", html) and (Path(folder) / "style.css").is_file():
        css += read_text(Path(folder) / "style.css")
    if "--background" not in css:
        return False
    return "prefers-color-scheme" not in css and '[data-theme="light"]' not in css


def upgrade_htm(html, folder, get_tpl, theme):
    """回傳 (新 html, 需寫入資料夾的 js/css)"""
    base = YT_RE.sub("", html)
    split = htm_is_split(base)
    dark = {"keep": htm_is_dark(base, folder), "auto": False, "dark": True}[theme]
    tpl, res = get_tpl(split, dark)
    src, chat = SRC_TAG_RE.search(base), PRE_RE.search(base)
    if not (src and chat):
        raise ValueError("找不到影片或聊天室資料，無法升級")
    title, setl, off = TITLE_RE.search(base), SET_RE.search(base), OFF_RE.search(base)
    new = tpl
    if title: new = TITLE_RE.sub(lambda m: title.group(0), new, count=1)
    new = SRC_TAG_RE.sub(lambda m: src.group(0), new, count=1)
    new = SET_RE.sub(lambda m: m.group(1) + (setl.group(2) if setl else "") + m.group(3), new, count=1)
    new = PRE_RE.sub(lambda m: m.group(1) + chat.group(2) + m.group(3), new, count=1)
    if off:
        new = new.replace('<pre id="live-chat-json-text">', off.group(0) + '<pre id="live-chat-json-text">', 1)
    if FIX_RE.search(html):  # 與 post_process 相同順序，結果才會一致
        new = inject_fix(new)
    c = yt_block_cfg(html)
    if c and c.get("id"):
        new = inject_yt(new, c["id"], bool(c.get("force")), bool(c.get("vertical")))
    return new, res


def offset_total(html):
    m = OFF_RE.search(html)
    return int(m.group(1)) if m else 0


def apply_offset(html, sec):
    """所有訊息時間加上 sec 秒（低於 0 視為 0，與 chat-player 相同），並記錄累計偏移"""
    cl = ChatLines(html)
    for i, o in cl.objs.items():
        for h in (o.get("replayChatItemAction"), o):
            if isinstance(h, dict) and "videoOffsetTimeMsec" in h:
                val = h["videoOffsetTimeMsec"]
                try:
                    ms = max(0, int(val) + sec * 1000)
                except (TypeError, ValueError):
                    break
                h["videoOffsetTimeMsec"] = str(ms) if isinstance(val, str) else ms
                cl.dirty.add(i)
                break
    new = cl.render()
    total = offset_total(new) + sec
    new = OFF_RE.sub("", new)
    return new.replace('<pre id="live-chat-json-text">',
                       f"<!--cpgui-offset:{total}-->" + '<pre id="live-chat-json-text">', 1)


def fix_nopic_offset(htm, s):
    """chat-player 加了 -no-download-pic 時 -offset 不會生效，在這裡補上"""
    off = int(s["offset"].strip() or 0)
    if not (s["no_pic"] and off):
        return
    write_text_atomic(htm, apply_offset(read_text(htm), off))
    q.put(f"已補套用時間偏移 {off} 秒（-no-download-pic 時 chat-player 不會套用）：{Path(htm).name}")


MIME = {".htm": "text/html; charset=utf-8", ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json", ".map": "application/json",
        ".mp4": "video/mp4", ".m4a": "audio/mp4", ".webm": "video/webm", ".png": "image/png", ".webp": "image/webp",
        ".jpg": "image/jpeg", ".gif": "image/gif", ".svg": "image/svg+xml", ".bmp": "image/bmp", ".txt": "text/plain; charset=utf-8"}
SRV = {"httpd": None, "port": 0, "key": "", "roots": {}, "tokens": {}}  # roots: 代碼 -> 資料夾；tokens: 資料夾 -> 代碼


class PlayHandler(BaseHTTPRequestHandler):
    server_version = "cpgui"

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.serve(False)

    def do_GET(self):
        self.serve(True)

    def do_POST(self):
        # 第二個程式（雙擊 htm 啟動）把 htm 交給這裡開啟
        if self.path != "/_open":
            return self.send_error(404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            d = json.loads(self.rfile.read(min(n, 65536)).decode("utf-8"))
            if d.get("key") != SRV["key"] or not os.path.isfile(d.get("path", "")):
                return self.send_error(403)
        except Exception:
            return self.send_error(400)
        ui(lambda p=d["path"]: open_htm(p, from_arg=True))
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()

    def serve(self, body):
        parts = urllib.parse.urlsplit(self.path).path.split("/", 3)  # ["", "r", 代碼, 相對路徑]
        if len(parts) < 4 or parts[1] != "r" or parts[2] not in SRV["roots"]:
            return self.send_error(404)
        root = SRV["roots"][parts[2]]
        rel = urllib.parse.unquote(parts[3]).replace("\\", "/")
        f = os.path.normpath(os.path.join(root, rel))
        if os.path.normcase(os.path.commonpath([root, f])) != os.path.normcase(root):
            return self.send_error(403)  # 不允許跳出資料夾
        if not os.path.isfile(f):
            return self.send_error(404)
        size = os.path.getsize(f)
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
        if rng and size:
            a, b = rng.groups()
            if a:
                start, end = int(a), min(int(b), size - 1) if b else size - 1
            elif b:
                start = max(size - int(b), 0)
            if start > end or start >= size:
                self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        ext = os.path.splitext(f)[1].lower()
        self.send_header("Content-Type", MIME.get(ext) or mimetypes.guess_type(f)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1 if size else 0))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")  # 讓 YouTube 收到 Referer
        self.end_headers()
        if not body or not size:
            return
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass  # 瀏覽器拖動時間軸時會中斷前一個請求


def start_server():
    if SRV["httpd"]:
        return SRV["port"]
    try:
        want = int(V["srv_port"].get().strip() or 18765)
    except ValueError:
        want = 18765
    last = None
    for port in [want] + list(range(want + 1, want + 20)):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), PlayHandler)
            break
        except OSError as e:
            last = e
    else:
        raise OSError(f"找不到可用的埠號（{want}～{want + 19}）：{last}")
    httpd.daemon_threads = True
    SRV.update(httpd=httpd, port=port, key=secrets.token_urlsafe(16))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        LOCK.write_text(json.dumps({"port": port, "key": SRV["key"], "pid": os.getpid()}), "utf-8")
    except OSError:
        pass
    if port != want:
        log(f"埠號 {want} 已被占用，改用 {port}（瀏覽器內記住的滿版／聊天室寬度設定會分開記錄）")
    log(f"本機播放伺服器已啟動：http://127.0.0.1:{port}/（關閉本程式即停止）")
    update_srv_status()
    return port


def stop_server():
    h = SRV["httpd"]
    if not h:
        return
    SRV.update(httpd=None, port=0, roots={}, tokens={})
    threading.Thread(target=lambda: (h.shutdown(), h.server_close()), daemon=True).start()
    try:
        if json.loads(LOCK.read_text("utf-8")).get("pid") == os.getpid():
            LOCK.unlink()
    except (OSError, ValueError):
        pass
    try:
        log("本機播放伺服器已停止")
        update_srv_status()
    except tk.TclError:
        pass  # 關閉視窗時


def serve_root_for(htm):
    """htm 所在資料夾；若影片路徑以 ../ 指到上層，改用共同的上層資料夾"""
    root = str(Path(htm).parent)
    try:
        with open(htm, encoding="utf-8", errors="replace") as f:
            head = f.read(512 * 1024)
        m = re.search(r'<source src="([^"]*)"', head)
        src = urllib.parse.unquote(m.group(1)).replace("\\", "/") if m else ""
        if src and not re.match(r"^[a-z][a-z0-9+.-]*:", src, re.I) and ".." in src.split("/"):
            video_dir = os.path.dirname(os.path.normpath(os.path.join(root, src)))
            root = os.path.commonpath([root, video_dir])
    except (OSError, ValueError):
        pass
    return os.path.normpath(root)


def open_htm(htm, from_arg=False):
    htm = os.path.abspath(htm)
    if not os.path.isfile(htm):
        return messagebox.showerror("無法開啟", f"找不到檔案：{htm}")
    try:
        port = start_server()
    except OSError as e:
        return messagebox.showerror("無法啟動伺服器", str(e))
    root_dir = serve_root_for(htm)
    tok = SRV["tokens"].get(os.path.normcase(root_dir))
    if not tok:
        tok = secrets.token_urlsafe(8)
        SRV["tokens"][os.path.normcase(root_dir)] = tok
        SRV["roots"][tok] = root_dir
    rel = Path(os.path.relpath(htm, root_dir)).as_posix()
    url = f"http://127.0.0.1:{port}/r/{tok}/" + urllib.parse.quote(rel)
    webbrowser.open(url)
    V["play_target"].set(htm)
    log(f"已用本機伺服器開啟：{Path(htm).name}")


def update_srv_status():
    if SRV["httpd"]:
        srv_lbl.configure(text=f"執行中：http://127.0.0.1:{SRV['port']}/", foreground="#2a8a2a")
    else:
        srv_lbl.configure(text="未啟動", foreground="#777777")


# ====================================================================
# yt-dlp / deno
# 新版 yt-dlp 抓 YouTube 需要 JS 執行環境（建議 deno）；yt-dlp 會自動找 PATH 與 yt-dlp 同資料夾，
# 放在其他位置時以 --js-runtimes deno:路徑 指定。
# ====================================================================
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
DENO_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"


def detect_tool(name, extra_dirs=()):
    """依序找：本程式資料夾、額外資料夾（例如 yt-dlp 所在資料夾）、系統 PATH"""
    for d in (APP_DIR,) + tuple(extra_dirs):
        for n in (name + ".exe", name):
            p = Path(d) / n
            if p.is_file():
                return str(p)
    return shutil.which(name) or ""


def ytdlp_path():
    p = V["ytdlp"].get().strip()
    return p if p and (Path(p).is_file() or shutil.which(p)) else ""


def deno_path():
    p = V["deno"].get().strip()
    return p if p and (Path(p).is_file() or shutil.which(p)) else ""


def deno_found_by_ytdlp(ytdlp, deno):
    """yt-dlp 自己會找 PATH 與 yt-dlp 同資料夾的 deno；找得到就不必加 --js-runtimes（與舊版補下載工具相同）"""
    yp = Path(ytdlp) if Path(ytdlp).is_file() else Path(shutil.which(ytdlp) or ytdlp)
    if any((yp.parent / n).is_file() for n in ("deno.exe", "deno")):
        return True
    w = shutil.which("deno")
    try:
        return bool(w) and os.path.samefile(w, deno)
    except OSError:
        return False


def ytdlp_info(ytdlp):
    """回傳 (版本字串, 距今天數)；yt-dlp 版本號是發布日期（例如 2026.11.20），取不到時天數為 None"""
    try:
        r = subprocess.run([ytdlp, "--version"], capture_output=True, timeout=20, creationflags=NOWIN)
        ver = (r.stdout or r.stderr).decode("utf-8", "replace").strip().splitlines()[0]
    except Exception as e:
        return f"無法取得（{e}）", None
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", ver)
    if not m:
        return ver, None
    try:
        import datetime
        return ver, (datetime.date.today() - datetime.date(*map(int, m.groups()))).days
    except ValueError:
        return ver, None


def auto_detect_tools():
    if not ytdlp_path():
        found = detect_tool("yt-dlp")
        if found:
            V["ytdlp"].set(found)
    if not deno_path():
        yd = ytdlp_path()
        found = detect_tool("deno", (Path(yd).parent,) if yd and Path(yd).is_file() else ())
        if found:
            V["deno"].set(found)


def run_tool(args, label, done=None, timeout=300):
    """背景執行工具並把輸出印到紀錄區"""
    def work():
        try:
            r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NOWIN)
            out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
            q.put(f"[{label}] " + (out or f"結束代碼 {r.returncode}"))
        except Exception as e:
            q.put(f"[{label}] 執行失敗: {e}")
        finally:
            if done:
                ui(done)
    threading.Thread(target=work, daemon=True).start()


def ytdlp_version():
    p = ytdlp_path()
    if not p: return messagebox.showerror("錯誤", "找不到 yt-dlp，請先選擇或下載")
    run_tool([p, "--version"], "yt-dlp 版本")


def deno_version():
    p = deno_path()
    if not p: return messagebox.showerror("錯誤", "找不到 deno，請先選擇或下載")
    run_tool([p, "--version"], "deno 版本")


def ask_tool_dir(default):
    d = filedialog.askdirectory(title="選擇存放資料夾", initialdir=str(default))
    return Path(d) if d else None


def download_file_to(url, dest, after=None, on_done=None):
    """下載到暫存檔再取代，檔案使用中時提示"""
    pq.put(("start", 0, "連線中…"))

    def work():
        try:
            q.put("下載中: " + url)
            data = fetch_bytes(url)
            if after:
                after(data)
            else:
                tmp = dest.with_name(dest.name + ".new")
                tmp.write_bytes(data)
                os.replace(tmp, dest)
                q.put(f"完成: {dest}")
                if on_done:
                    ui(on_done)
        except PermissionError:
            q.put(f"無法寫入 {dest}，可能正在執行中，請關閉後再試")
        except Exception as e:
            q.put(f"下載失敗: {e}")
        finally:
            pq.put(("end",))
    threading.Thread(target=work, daemon=True).start()


def ytdlp_update():
    p = ytdlp_path()
    if p and Path(p).is_file():
        # 官方 exe 可用 -U 自我更新；pip 安裝的會提示改用 pip
        b_ytu.configure(state="disabled")
        return run_tool([p, "-U"], "yt-dlp 更新", done=lambda: b_ytu.configure(state="normal"))
    d = ask_tool_dir(APP_DIR)
    if not d: return
    dest = d / "yt-dlp.exe"
    download_file_to(YTDLP_URL, dest, on_done=lambda: V["ytdlp"].set(str(dest)))


def deno_update():
    p = deno_path()
    if p and Path(p).is_file():
        b_dnu.configure(state="disabled")
        return run_tool([p, "upgrade"], "deno 更新", done=lambda: b_dnu.configure(state="normal"), timeout=600)
    yd = ytdlp_path()
    d = ask_tool_dir(Path(yd).parent if yd and Path(yd).is_file() else APP_DIR)  # 建議放在 yt-dlp 旁邊
    if not d: return

    def extract(data):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            safe_extract(z, d)
        exe = d / "deno.exe"
        ui(lambda: V["deno"].set(str(exe)))
        q.put(f"完成: {exe}")
    download_file_to(DENO_URL, d / "deno.exe", after=extract)


def update_tool_status(*_):
    y, d = ytdlp_path(), deno_path()
    parts = ["yt-dlp：" + ("已找到" if y else "未找到（抓聊天室需要）"),
             "deno：" + ("已找到" if d else "未找到（建議安裝，否則部分 YouTube 影片可能抓不到）")]
    tool_lbl.configure(text="　".join(parts), foreground="#2a8a2a" if y and d else "#c07000")


# ====================================================================
# 抓聊天室（整合自 fetch_live_chat_gui）
# 用影片檔名中的 11 碼 ID 呼叫 yt-dlp 下載聊天室，改名為「影片檔名.live_chat.json」。
# 檔名太長時改存「影片檔名.json」，再不行才用「日期-影片ID.live_chat.json」；三種 GUI 都能自動配對。
# cookies 檔案只交給 yt-dlp 暫時副本（yt-dlp 結束時會把 cookies 寫回檔案，可能讓原檔提早失效）。
# ====================================================================
FETCH_EXTS = {".mp4", ".mkv", ".ts", ".webm", ".m4v", ".mov", ".flv", ".avi"}
TMP_PREFIX = "__ytdlp_chat_tmp_"
COMPLETE_TMP_RE = re.compile(r"^" + re.escape(TMP_PREFIX) + r"(?P<id>[A-Za-z0-9_-]{11})\.live_chat\.json$")
DATE_PREFIX_RE = re.compile(r"^(?P<date>\d{4}[-._]\d{2}[-._]\d{2})(?=-)")
BROWSERS = ["firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium", "whale", "safari"]
COOKIE_SOURCES = {"none": "不使用", "file": "cookies 檔案", "browser": "瀏覽器"}
AUTH_HINTS = ["join this channel", "members-only", "members only", "this video is available to this channel",
              "sign in to confirm your age", "please sign in", "sign in to view this video",
              "this is a private video", "video is private", "this video requires payment", "premieres in"]
# 不會因重抓而改變的錯誤：「重抓失敗項目」不列入
PERM_ERRORS = ["private video", "video is private", "video unavailable", "video is unavailable",
               "video is not available", "this video has been removed", "no longer available",
               "has been terminated", "this video does not exist"]
# YouTube 暫時性錯誤（cookies 工作階段輪替、請求太頻繁等）：等一下自動重試
TRANSIENT_ERRORS = ["page needs to be reloaded", "http error 429", "too many requests",
                    "http error 503", "timed out", "connection reset", "remote end closed connection"]
RETRY_WAITS = (10, 30)  # 自動重試前等待秒數（次數 = 長度）
fetch_stop = threading.Event()
fetch_failed = []  # 上次抓取可重抓的失敗項目：(影片 Path, 影片 ID)


def fetch_videos(folder, recursive):
    if recursive:
        for r, dns, fns in os.walk(folder):
            dns[:] = [d for d in dns if d not in (BACKUP_DIR, "images")]
            for f in fns:
                if os.path.splitext(f)[1].lower() in FETCH_EXTS:
                    yield Path(r) / f
    else:
        for e in os.scandir(folder):
            if e.is_file() and os.path.splitext(e.name)[1].lower() in FETCH_EXTS:
                yield Path(e.path)


def chat_names(video, vid):
    """依序嘗試的聊天室檔名：影片檔名.live_chat.json → 影片檔名.json → 日期-影片ID.live_chat.json"""
    video = Path(video)
    m = DATE_PREFIX_RE.match(video.stem)
    last = (f"{m.group('date')}-{vid}" if m else vid) + LC
    return [video.with_suffix(LC), video.with_suffix(".json"), video.with_name(last)]


def existing_chat(video, vid):
    for i, p in enumerate(chat_names(video, vid or "x" * 11)):
        if safe_is_file(p) and (i == 0 or is_live_chat_json(p)):
            return p
    return None


def is_name_error(e):
    """檔名過長或含不支援字元（以作業系統回報為準，不自己猜字數）
    WinError 206 路徑過長 / 123 語法錯誤 / 87 參數錯誤；errno 36 ENAMETOOLONG / 22 EINVAL"""
    return getattr(e, "winerror", None) in (206, 123, 87) or getattr(e, "errno", None) in (36, 22)


def finalize_chat(src, video, vid):
    """暫存檔改成正式檔名；回傳 (最終路徑, 備註) 或 (None, 錯誤)"""
    last = None
    for i, dest in enumerate(chat_names(video, vid)):
        try:
            os.replace(src, dest)
            return dest, ("" if i == 0 else "原檔名過長或含不支援字元，改存為較短的檔名")
        except OSError as e:
            if not is_name_error(e):
                return None, f"重新命名失敗: {e}"
            last = e
    return None, f"所有檔名都無法使用: {last}"


def valid_chat_tail(path):
    """live_chat.json 每行一個 JSON；最後一行能解析才算完整（排除合併到一半的暫存檔）"""
    try:
        size = os.path.getsize(path)
        if not size:
            return False
        with open(path, "rb") as f:
            f.seek(max(0, size - 8192))
            lines = [l for l in f.read().decode("utf-8", "ignore").strip().splitlines() if l.strip()]
        if not lines:
            return False
        json.loads(lines[-1])
        return True
    except (OSError, ValueError):
        return False


def remove_retry(p, attempts=5):
    for i in range(attempts):
        try:
            os.remove(p)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(0.3)
    return False


def cleanup_fetch_tmp(folder, recursive, id_map):
    """清理 __ytdlp_chat_tmp_*：完整下載但未改名的先驗證再復原，其餘（未完成的分段檔等）刪除"""
    recovered, removed = [], 0
    dirs = ((r, fns) for r, _d, fns in os.walk(folder)) if recursive else [(folder, os.listdir(folder))]
    for r, fns in dirs:
        for f in fns:
            if not f.startswith(TMP_PREFIX):
                continue
            full = os.path.join(r, f)
            m = COMPLETE_TMP_RE.match(f)
            video = id_map.get(m.group("id")) if m else None
            if video and not existing_chat(video, m.group("id")) and valid_chat_tail(full):
                dest, _ = finalize_chat(full, video, m.group("id"))
                if dest:
                    recovered.append(dest); continue
            if remove_retry(full):
                removed += 1
    return recovered, removed


def make_cookie_copy(src):
    try:
        fd, tmp = tempfile.mkstemp(prefix="ytdlp_cookies_", suffix=".txt")
        os.close(fd)
        shutil.copyfile(src, tmp)
        return tmp
    except OSError:
        return None


def popen_kwargs():
    kw = {"creationflags": NOWIN | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    if hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kw["startupinfo"] = si
    return kw


def run_ytdlp(cmd):
    """執行 yt-dlp；按「停止」時先送 CTRL_BREAK 讓 yt-dlp 清掉自己的分段暫存檔。回傳 (代碼, 輸出)"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"; env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **popen_kwargs())
    except FileNotFoundError:
        return 1, f"ERROR: 找不到 yt-dlp：{cmd[0]}"
    lines, lq = [], queue.Queue()

    def reader():  # 另開執行緒讀輸出，按停止時不用等 yt-dlp 印下一行
        for raw in p.stdout:
            lq.put(raw.decode("utf-8", "replace"))
        lq.put(None)
    threading.Thread(target=reader, daemon=True).start()
    while True:
        try:
            line = lq.get(timeout=0.2)
        except queue.Empty:
            if fetch_stop.is_set():
                try:
                    p.send_signal(signal.CTRL_BREAK_EVENT) if hasattr(signal, "CTRL_BREAK_EVENT") else p.terminate()
                except (OSError, ValueError):
                    p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
                return 130, "".join(lines)
            continue
        if line is None:
            break
        lines.append(line)
    return p.wait(), "".join(lines)


def error_reason(out):
    lines = [l.strip() for l in out.strip().splitlines() if l.strip()]
    if not lines:
        return "未知錯誤（yt-dlp 沒有輸出）"
    return next((l for l in reversed(lines) if l.upper().startswith("ERROR")), lines[-1])


def download_chat(s, vid, folder, cookie_args, dry):
    """回傳 (狀態 ok/no_chat/error/stopped, 暫存檔, 輸出)"""
    tmp_name = TMP_PREFIX + vid
    cmd = [s["_ytdlp"], "--skip-download", "--write-subs", "--sub-langs", "live_chat",
           "--encoding", "utf-8", "--no-warnings", "--no-progress",
           "-o", os.path.join(folder, tmp_name + ".%(ext)s"), f"https://www.youtube.com/watch?v={vid}"]
    if s["_deno"] and s.get("_deno_flag"):  # yt-dlp 自己找不到 deno 時才指定路徑
        cmd[1:1] = ["--js-runtimes", "deno:" + s["_deno"]]
    cmd[1:1] = cookie_args
    if dry:
        shown = list(cmd)
        q.put("DRY-RUN: " + subprocess.list2cmdline(shown))
        return "ok", None, ""
    copy = None
    if "--cookies" in cmd:
        i = cmd.index("--cookies")
        copy = make_cookie_copy(cmd[i + 1])
        if copy:
            cmd[i + 1] = copy
        else:
            del cmd[i:i + 2]
            q.put("[警告] 無法建立 cookies 暫時副本，這次不套用 cookies（避免改寫原檔）")
    try:
        rc, out = run_ytdlp(cmd)
    finally:
        if copy:
            remove_retry(copy)
    tmp_chat = os.path.join(folder, tmp_name + LC)
    if os.path.exists(tmp_chat):
        return "ok", tmp_chat, out
    for f in os.listdir(folder):  # 清掉這次的分段檔
        if f.startswith(tmp_name):
            remove_retry(os.path.join(folder, f))
    if rc == 130:
        return "stopped", None, out
    return ("no_chat" if rc == 0 else "error"), None, out


def convert_after_fetch(s, video, chat):
    """抓完聊天室後直接轉換成 htm（沿用「轉換」分頁的設定，htm 輸出在影片旁）"""
    if Path(video).suffix.lower() not in VIDEO_EXT:
        q.put(f"  略過轉換（chat-player 只支援 mp4 / webm）：{Path(video).name}")
        return False
    sl = Path(video).parent / "set-list.txt"
    s2 = dict(s, target=str(video), chat_json=str(chat), output="", out_dir="",
              set_list=str(sl) if sl.is_file() else "")
    cmd = build(s2, target=video, chat_json=chat, batch=True)
    p = subprocess.Popen(cmd, cwd=Path(video).parent, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, creationflags=NOWIN)
    for line in p.stdout:
        q.put("  " + line.decode("utf-8", "replace").rstrip())
    if p.wait() != 0:
        q.put("  轉換失敗"); return False
    htm = htm_out_path(s2, video, Path(video).parent)
    try:
        fix_nopic_offset(htm, s2)
        vid = vid_for_new_htm(Path(video).stem, htm) if s2["yt_fallback"] else None
        post_process(htm, s2, vid, vertical=guess_vertical(Path(video).stem))
    except Exception as e:
        q.put(f"  加入顯示修正／YouTube 備援失敗: {e}")
    q.put(f"  已轉換：{htm.name}")
    return True


def is_retryable(reason):
    r = reason.lower()
    return not any(h in r for h in PERM_ERRORS)


def update_retry_btn():
    btn_fretry.configure(text=f"重抓失敗項目（{len(fetch_failed)}）" if fetch_failed else "重抓失敗項目",
                         state="normal" if fetch_failed and str(btn_fetch["state"]) != "disabled" else "disabled")


def retry_fetch():
    if not fetch_failed:
        return messagebox.showinfo("提示", "沒有可重抓的失敗項目")
    run_fetch(retry=list(fetch_failed))


def run_fetch(retry=None):
    """retry：只重抓這些 (影片 Path, ID)，沿用目前的 cookies 等設定"""
    s = snap()
    t = Path(s["fetch_target"]) if s["fetch_target"] else None
    if retry is None and (not t or not t.exists()): return messagebox.showerror("無法執行", "找不到影片檔或資料夾")
    if retry is not None:
        retry = [(v, vid) for v, vid in retry if v.exists()]
        if not retry: return messagebox.showerror("無法執行", "失敗項目的影片檔都已不存在")
    s["_ytdlp"], s["_deno"] = ytdlp_path(), deno_path()
    if not s["_ytdlp"]: return messagebox.showerror("無法執行", "找不到 yt-dlp，請在上方選擇或下載")
    s["_deno_flag"] = bool(s["_deno"]) and not deno_found_by_ytdlp(s["_ytdlp"], s["_deno"])
    if s["fetch_convert"] and not s["fetch_dry"] and not Path(s["exe"]).is_file():
        return messagebox.showerror("無法執行", "勾選了自動轉換，但找不到 chatplayer.exe")
    manual = None
    if retry is None and t.is_file():
        if t.suffix.lower() not in FETCH_EXTS:
            return messagebox.showerror("無法執行", "請選擇影片檔")
        manual = parse_vid(s["fetch_vid"])
        if manual == "":
            return messagebox.showerror("無法執行", "影片網址或 ID 格式不正確")
    cookie_file = s["cookie_file"].strip().strip('"') or str(APP_DIR / "cookies.txt")
    src = s["cookie_source"]
    if src == "file" and not Path(cookie_file).is_file():
        if not messagebox.askyesno("找不到 cookies 檔案", f"找不到 {cookie_file}，要不使用 cookies 繼續嗎？"):
            return
        src = "none"
    cookie_args = (["--cookies", cookie_file] if src == "file"
                   else ["--cookies-from-browser", s["cookie_browser"]] if src == "browser" else [])
    if not s["_deno"]:
        q.put("[提醒] 找不到 deno，部分 YouTube 影片可能抓不到聊天室；可在上方按「下載／更新」安裝")
    save()
    fetch_stop.clear()
    set_busy(True)
    btn_fstop.configure(state="normal")

    def work():
        dry = s["fetch_dry"]
        cnt = dict(ok=0, skip=0, no_chat=0, failed=0, noid=0, conv=0)
        no_chat, failed, noid, renamed = [], [], [], []
        retry_next = []  # 這次可重抓的失敗項目
        try:
            if retry is not None:
                videos = [v for v, _ in retry]
                id_of = {v: vid for v, vid in retry}
                folders = sorted({str(v.parent) for v in videos})
                recursive = False
            else:
                folder = t.parent if t.is_file() else t
                recursive = s["fetch_recursive"] and t.is_dir()
                videos = [t] if t.is_file() else sorted(fetch_videos(t, recursive))
                id_of = {v: (manual if (manual and v == t) else extract_id(v.stem)) for v in videos}
                folders = [str(folder)]
            id_map = {vid: v for v, vid in id_of.items() if vid}
            if not dry:
                for fd in folders:
                    rec, rm = cleanup_fetch_tmp(fd, recursive, id_map)
                    for r in rec: q.put(f"復原先前已下載但未改名的聊天室：{Path(r).name}")
                    if rm: q.put(f"清除 {rm} 個不完整的暫存檔")
            # 記錄實際使用的 yt-dlp 與 deno，方便判斷問題（不同工具可能用到不同版本的 yt-dlp）
            ver, age = ytdlp_info(s["_ytdlp"])
            q.put(f"使用 yt-dlp：{s['_ytdlp']}（版本 {ver}）")
            q.put("使用 deno：" + (f"{s['_deno']}（以 --js-runtimes 指定）" if s["_deno_flag"]
                                   else f"{s['_deno']}（yt-dlp 自動找到）" if s["_deno"] else "未找到"))
            if age is not None and age > 30:
                q.put(f"[提醒] yt-dlp 版本已是 {age} 天前發布，YouTube 經常變動，建議先按 yt-dlp 的「下載／更新」")
            q.put(("重抓上次失敗的項目：" if retry is not None else "") + f"共 {len(videos)} 部影片"
                  + ("（Dry-run：只預覽指令，不下載）" if dry else ""))
            for n, v in enumerate(videos, 1):
                if fetch_stop.is_set():
                    q.put("已停止"); break
                vid = id_of.get(v)
                have = existing_chat(v, vid)
                if have:
                    q.put(f"[{n}/{len(videos)}] 略過（已有聊天室 {have.name}）：{v.name}")
                    cnt["skip"] += 1; continue
                if not vid:
                    q.put(f"[{n}/{len(videos)}] 略過（取不到影片 ID）：{v.name}")
                    cnt["noid"] += 1; noid.append(v.name); continue
                force = src != "none" and not s["cookie_auto"]
                q.put(f"[{n}/{len(videos)}] 抓取中{'（套用 cookies）' if force else ''}：{v.name}  ID={vid}")
                st, tmp, out = download_chat(s, vid, str(v.parent), cookie_args if force else [], dry)
                if st in ("error", "no_chat") and cookie_args and not force and any(
                        h in out.lower() for h in AUTH_HINTS):
                    q.put("  偵測到需要登入／會員資格，改用 cookies 重試")
                    force = True
                    st, tmp, out = download_chat(s, vid, str(v.parent), cookie_args, dry)
                for wait in RETRY_WAITS:  # 暫時性錯誤：等一下再試
                    if st != "error" or dry or not any(h in out.lower() for h in TRANSIENT_ERRORS):
                        break
                    q.put(f"  暫時性錯誤：{error_reason(out)}；{wait} 秒後重試")
                    if fetch_stop.wait(wait):
                        st = "stopped"; break
                    st, tmp, out = download_chat(s, vid, str(v.parent), cookie_args if force else [], dry)
                if st == "stopped":
                    q.put("已停止"); break
                if dry:
                    continue
                if st == "error":
                    r = error_reason(out); q.put(f"  失敗：{r}")
                    cnt["failed"] += 1; failed.append((v.name, r))
                    if is_retryable(r): retry_next.append((v, vid))
                    continue
                if st == "no_chat":
                    q.put("  沒有聊天室重播可下載（可能非直播、聊天室關閉或影片下架）")
                    cnt["no_chat"] += 1; no_chat.append(v.name); continue
                dest, note = finalize_chat(tmp, v, vid)
                if not dest:
                    q.put(f"  失敗：{note}"); cnt["failed"] += 1; failed.append((v.name, note))
                    retry_next.append((v, vid)); continue
                cnt["ok"] += 1
                q.put(f"  完成：{dest.name}" + (f"（{note}）" if note else ""))
                if note: renamed.append(dest.name)
                if s["fetch_convert"] and convert_after_fetch(s, v, dest):
                    cnt["conv"] += 1
            if not dry:
                if retry is not None and fetch_stop.is_set():  # 重抓中途停止：沒輪到的保留，下次可繼續重抓
                    done_v = {x for x, _ in retry_next} | set(videos[:n - 1] if videos else [])
                    retry_next.extend((v, vid) for v, vid in retry if v not in done_v and v not in
                                      {x for x, _ in retry_next})
                for fd in folders:
                    rec, rm = cleanup_fetch_tmp(fd, recursive, id_map)
                    for r in rec: q.put(f"復原聊天室：{Path(r).name}")
                    if rm: q.put(f"清除 {rm} 個不完整的暫存檔")
                q.put("—— 抓聊天室結果 ——")
                q.put(f"成功 {cnt['ok']}" + (f"（已轉換 {cnt['conv']}）" if s["fetch_convert"] else "")
                      + f"｜已有略過 {cnt['skip']}｜沒有聊天室 {cnt['no_chat']}｜取不到 ID {cnt['noid']}｜失敗 {cnt['failed']}")
                for title, items in (("檔名太長、改存較短檔名", renamed), ("沒有聊天室重播（非失敗）", no_chat),
                                     ("取不到影片 ID", noid)):
                    if items:
                        q.put(f"{title}（{len(items)}）：")
                        for x in items: q.put("  " + x)
                if failed:
                    q.put(f"失敗（{len(failed)}）：")
                    for name, r in failed: q.put(f"  {name}\n      原因：{r}")
                    perm = len(failed) - len([1 for x in failed if is_retryable(x[1])])
                    if perm:
                        q.put(f"其中 {perm} 個為私人／已下架影片，不列入重抓")
                if retry_next:
                    q.put(f"可按「重抓失敗項目（{len(retry_next)}）」只重抓失敗的影片"
                          "（若一直出現 The page needs to be reloaded：先按 yt-dlp 的「下載／更新」更新到最新版；"
                          "仍不行再關閉 Firefox 重試，或改用匯出的 cookies.txt）")
                fetch_failed[:] = retry_next
        except Exception as e:
            q.put(f"抓聊天室失敗: {e}")
        finally:
            def done():
                set_busy(False); btn_fstop.configure(state="disabled"); update_retry_btn()
            ui(done)
    threading.Thread(target=work, daemon=True).start()


def stop_fetch():
    fetch_stop.set()
    btn_fstop.configure(state="disabled")
    log("停止中…（等待 yt-dlp 結束並清理暫存檔）")


def update_cookie_ui(*_):
    src = V["cookie_source"].get()
    cb_browser.configure(state="readonly" if src == "browser" else "disabled")
    for w in (e_cookie,) + tuple(b_cookie):
        w.configure(state="normal" if src == "file" else "disabled")
    chk_cookie_auto.configure(state="normal" if src != "none" else "disabled")
    if src == "none":
        msg = "不套用 cookies（會員限定影片會抓不到）"
    else:
        timing = "偵測到需要登入／會員限定時才套用" if V["cookie_auto"].get() else "每部影片都套用"
        if src == "file":
            f = V["cookie_file"].get().strip() or str(APP_DIR / "cookies.txt")
            msg = (f"{'已找到' if Path(f).is_file() else '找不到'} {f}｜{timing}｜只交給 yt-dlp 暫時副本，不會改寫原檔")
        else:
            msg = f"{timing}｜讀取前建議先關閉該瀏覽器；Chrome／Edge 新版常讀不到，建議用 Firefox 或 cookies 檔案"
    cookie_lbl.configure(text=msg)


# ====================================================================
# 共用：背景工作狀態
# ====================================================================
def set_busy(b):
    st = "disabled" if b else "normal"
    for w in (btn_run, btn_chat, btn_fix, btn_apply, btn_fetch):
        w.configure(state=st)
    update_retry_btn()


def post_process(htm, s, vid=None, force=False, vertical=False):
    """產生 htm 後：顯示修正、YouTube 備援（vid 為 None 則不加）"""
    html = read_text(htm)
    if not is_cp_htm(html):
        raise ValueError("不是 chat-player 產生的 htm")
    if s["disp_fix"]:
        html = inject_fix(html)
    if vid:
        html = inject_yt(html, vid, force, vertical)
    write_text_atomic(htm, html)


def validate():
    exe, t = V["exe"].get(), V["target"].get()
    if not Path(exe).is_file(): return "找不到主程式"
    if not t or not Path(t).exists(): return "找不到影片檔或資料夾"
    if Path(t).is_file() and Path(t).suffix.lower() not in VIDEO_EXT:
        if not messagebox.askyesno("警告", "README 說只支援 mp4 / webm（mkv 無法播放），仍要繼續？"):
            return "已取消"
    if is_dir_mode() and V["output"].get():
        if not messagebox.askyesno("警告", "目錄模式下指定 -output 會讓所有影片輸出同一檔名而互相覆蓋，仍要繼續？"):
            return "已取消"
    try: int(V["offset"].get().strip() or 0)
    except ValueError: return "offset 必須是整數（可為負數）"


def htm_out_path(s, video, cwd):
    """推算 chat-player 的輸出 htm 位置（與 proc.go 相同邏輯）"""
    name = s["output"] or (str(video) + ".htm")
    out = Path(name) if Path(name).is_absolute() else Path(cwd) / name
    if s["out_dir"]:
        out = Path(s["out_dir"]) / out.name
    return out


def run():
    err = validate()
    if err: return messagebox.showerror("無法執行", err)
    save()
    s = snap()  # 先取快照，背景執行緒不直接讀 Tk 變數
    t = Path(s["target"])
    batch = t.is_dir() and s["id_match"]

    if batch:
        vids = sorted(list(t.glob("*.webm")) + list(t.glob("*.mp4")))
        if not vids:
            return messagebox.showerror("無法執行", "資料夾內找不到 mp4 / webm")
        jobs = list(vids)
    else:
        jobs = [None]
    cwd = t if t.is_dir() else t.parent
    set_busy(True)

    def work():
        ok = skip = fail = 0
        no_id = []
        t0 = time.time() - 2

        def add_yt(video):
            htm = htm_out_path(s, video, cwd)
            if not htm.is_file() or htm.stat().st_mtime < t0:
                return
            try:
                fix_nopic_offset(htm, s)
            except Exception as e:
                q.put(f"補套用時間偏移失敗（{htm.name}）: {e}")
            vid = vid_for_new_htm(Path(video).stem, htm) if s["yt_fallback"] else None
            if s["yt_fallback"] and not vid:
                no_id.append(htm.name)
            try:
                post_process(htm, s, vid, vertical=guess_vertical(Path(video).stem))
            except Exception as e:
                q.put(f"加入顯示修正／YouTube 備援失敗（{htm.name}）: {e}")
        try:
            idx = index_json(t) if batch else None
            for v in jobs:
                if batch:
                    j, how = find_json(v, True, idx)
                    if not j:
                        q.put(f"略過（找不到對應 json）：{v.name}"); skip += 1; continue
                    q.put(f"[{how}] {v.name}  <->  {j.name}")
                    cmd = build(s, target=v, chat_json=j, batch=True)
                else:
                    cmd = build(s)
                q.put("> " + subprocess.list2cmdline(cmd))
                p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, creationflags=NOWIN)
                for line in p.stdout:
                    q.put(line.decode("utf-8", "replace").rstrip())
                rc = p.wait()
                if rc == 0:
                    ok += 1
                    if v is not None:
                        add_yt(v)
                    elif t.is_dir():  # chat-player 自己處理整個資料夾
                        for x in sorted(list(t.glob("*.webm")) + list(t.glob("*.mp4"))):
                            add_yt(x)
                    else:
                        add_yt(t)
                else: fail += 1; q.put(f"失敗，代碼 {rc}")
            q.put(f"結束：成功 {ok}，略過 {skip}，失敗 {fail}")
            if no_id:
                q.put(f"取不到影片 ID、未加入 YouTube 備援（{len(no_id)}）：")
                for n in no_id: q.put("  " + n)
            if fail == 0 and ok and s["open_after"]:
                out = Path(s["out_dir"]) if s["out_dir"] else cwd
                if out.is_dir(): os.startfile(out)
        except Exception as e:
            q.put(f"執行失敗: {e}")
        finally:
            ui(lambda: set_busy(False))
    threading.Thread(target=work, daemon=True).start()


# ====================================================================
# 純聊天室：chat-player 一定要有影片檔，所以在暫存資料夾放一個空的 mp4 讓它產生 htm，
# 產生後改成直接用 YouTube 播放（暫存檔會刪除，不會碰到真正的影片）。
# ====================================================================
def run_chat():
    s = snap()
    if not Path(s["exe"]).is_file(): return messagebox.showerror("無法執行", "找不到主程式")
    t = Path(s["chat_target"]) if s["chat_target"] else None
    if not t or not t.exists(): return messagebox.showerror("無法執行", "找不到聊天室 json 或資料夾")
    try: int(s["offset"].strip() or 0)
    except ValueError: return messagebox.showerror("無法執行", "offset 必須是整數（可為負數）")
    manual = None
    if t.is_file():
        if not is_chat_file(t):
            return messagebox.showerror("無法執行", f"請選擇聊天室紀錄檔（{LC}，或檔名太長時改存的 .json）")
        manual = parse_vid(s["chat_vid"])
        if manual == "":
            return messagebox.showerror("無法執行", "影片網址或 ID 格式不正確")
        jobs = [t]
    else:
        jobs = sorted(p for p in t.iterdir() if p.is_file() and is_chat_file(p))
        if not jobs:
            return messagebox.showerror("無法執行", f"資料夾內找不到 {LC}")
    save()
    set_busy(True)

    def work():
        ok = fail = 0
        no_id = []
        try:
            for j in jobs:
                stem = chat_stem(j.name)
                vid = manual or extract_id(stem) or id_from_chat(chat_head(j))
                if not vid:
                    no_id.append(j.name); continue
                out = j.parent / (stem + ".htm")
                q.put(f"[{vid}] {j.name}  ->  {out.name}")
                with tempfile.TemporaryDirectory(prefix="cpgui_") as td:
                    dummy = Path(td) / (stem + ".mp4")
                    dummy.touch()
                    cmd = [s["exe"], "-chat-json", str(j), "-out-dir", str(j.parent), "-output", out.name]
                    off = s["offset"].strip()
                    if off and off != "0": cmd += ["-offset", off]
                    if s["no_pic"]: cmd.append("-no-download-pic")
                    if s["split"]: cmd.append("-split-res")
                    if s["dark"]: cmd.append("-force-dark")
                    cmd.append(str(dummy))
                    q.put("> " + subprocess.list2cmdline(cmd))
                    p = subprocess.Popen(cmd, cwd=j.parent, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, creationflags=NOWIN)
                    for line in p.stdout:
                        q.put(line.decode("utf-8", "replace").rstrip())
                    rc = p.wait()
                if rc != 0 or not out.is_file():
                    fail += 1; q.put(f"失敗，代碼 {rc}"); continue
                try:
                    html = read_text(out)
                    html = re.sub(r'(<source src=")[^"]*(")', r"\1\2", html, count=1)
                    html = re.sub(r"<title>.*?</title>", lambda m: f"<title>{stem} - YouTube</title>",
                                  html, count=1, flags=re.S)
                    write_text_atomic(out, html)
                    post_process(out, s, vid, force=True, vertical=guess_vertical(stem))
                    fix_nopic_offset(out, s)
                    ok += 1
                except Exception as e:
                    fail += 1; q.put(f"加入 YouTube 播放失敗: {e}")
            q.put(f"純聊天室結束：成功 {ok}，失敗 {fail}，無影片 ID 略過 {len(no_id)}")
            for n in no_id: q.put("  無影片 ID：" + n)
            if fail == 0 and ok and s["open_after"]:
                os.startfile(jobs[0].parent)
        except Exception as e:
            q.put(f"執行失敗: {e}")
        finally:
            ui(lambda: set_busy(False))
    threading.Thread(target=work, daemon=True).start()


# ====================================================================
# 修復分頁
# ====================================================================
manual_groups = {}  # ident -> dict(cat, label, count, htms:set, chosen)


def run_fix():
    s = snap()
    t = Path(s["fix_target"]) if s["fix_target"] else None
    if not t or not t.exists(): return messagebox.showerror("無法執行", "找不到 htm 檔或資料夾")
    try: fix_off = int(s["fix_offset"].strip() or 0)
    except ValueError: return messagebox.showerror("無法執行", "時間偏移必須是整數（可為負數）")
    if not (s["fix_upgrade"] or s["fix_yt"] or s["fix_img"] or s["disp_fix"] or fix_off):
        return messagebox.showerror("無法執行", "請至少勾選一項修復內容")
    if s["fix_upgrade"] and not Path(s["exe"]).is_file():
        return messagebox.showerror("無法執行", "升級播放器需要 chatplayer.exe，請先在上方選擇主程式")
    single = t.is_file()
    manual_vid = parse_vid(s["fix_vid"]) if single else None
    if manual_vid == "":
        return messagebox.showerror("無法執行", "影片網址或 ID 格式不正確")
    if single and s["fix_json"] and not Path(s["fix_json"]).is_file():
        return messagebox.showerror("無法執行", "找不到指定的原始聊天室 json")
    if s["fix_alt_dir"] and not Path(s["fix_alt_dir"]).is_dir():
        return messagebox.showerror("無法執行", "找不到補圖搜尋資料夾")
    jobs = [t] if single else sorted(p for p in t.glob("*.htm") if p.is_file())
    if not jobs:
        return messagebox.showerror("無法執行", "資料夾內找不到 htm")
    save()
    set_busy(True)
    manual_groups.clear()
    refresh_tree()

    def work():
        dl = Downloader()
        _url_map_cache.clear()
        _valid_cache.clear()
        alt_same = {}  # htm 所在資料夾 -> AltIndex
        alt_extra = AltIndex(s["fix_alt_dir"], recursive=True) if s["fix_alt_dir"] else None
        summary = dict(yt=0, noid=[], skip=[], fixed=0, failed=0, nojson=[], up=0, uperr=[], corrupt=0, alt=0,
                       removed=0, removed_htm=0)
        groups = {}
        tpls = {}
        res_done = set()
        theme = THEMES.get(s["fix_theme"], "keep")

        def get_tpl(split, dark):
            key = (split, dark)
            if key not in tpls:
                try:
                    tpls[key] = make_template(s["exe"], split, dark)
                except Exception as e:
                    tpls[key] = e
            if isinstance(tpls[key], Exception):
                raise tpls[key]
            return tpls[key]
        try:
            if s["fix_upgrade"]:
                try:
                    r = subprocess.run([s["exe"], "-version"], capture_output=True, timeout=10, creationflags=NOWIN)
                    q.put("升級目標：" + (r.stdout or r.stderr).decode("utf-8", "replace").strip())
                except Exception:
                    pass
            for n, h in enumerate(jobs, 1):
                pq.put(("start", 0, f"修復中 {n}/{len(jobs)}"))
                try:
                    html = read_text(h)
                except OSError as e:
                    q.put(f"讀取失敗 {h.name}: {e}"); continue
                if not is_cp_htm(html):
                    summary["skip"].append(h.name); continue
                new = html
                notes = []
                res = {}
                if s["fix_upgrade"]:
                    try:
                        up, res = upgrade_htm(new, h.parent, get_tpl, theme)
                        if up != new:
                            new = up; summary["up"] += 1; notes.append("播放器已升級")
                        else:
                            notes.append("播放器已是最新")
                    except Exception as e:
                        summary["uperr"].append(h.name); notes.append(f"升級失敗：{e}")
                if fix_off:
                    try:
                        new = apply_offset(new, fix_off)
                        notes.append(f"時間偏移 {fix_off:+d} 秒（累計 {offset_total(new):+d}）")
                    except ValueError as e:
                        notes.append(f"時間偏移略過：{e}")
                if has_native_display(new) and FIX_RE.search(new):
                    new = inject_fix(new); notes.append("已內建顯示修正（chat-player 1.2.0+），移除舊的顯示修正")
                elif s["disp_fix"] and not has_native_display(new):
                    fixed = inject_fix(new)
                    if fixed != new:
                        new = fixed; notes.append("顯示修正")
                if s["fix_yt"]:
                    vid = manual_vid or id_from_htm(h, html)
                    if vid:
                        old = yt_block_cfg(html)
                        if old is None:  # 第一次加入：依標題／檔名猜直式
                            title = TITLE_RE.search(html)
                            vert = guess_vertical(h.name, title.group(0) if title else "")
                        else:
                            vert = bool(old.get("vertical"))
                        new = inject_yt(new, vid, bool((old or {}).get("force")), vert)
                        summary["yt"] += 1; notes.append(f"YouTube 備援 {vid}")
                    else:
                        summary["noid"].append(h.name)
                if s["fix_img"]:
                    try:
                        cl = ChatLines(new)
                        sj = json_for_htm(h, s["fix_json"] if single else None)
                        if h.parent not in alt_same:
                            alt_same[h.parent] = AltIndex(h.parent)
                        alts = [alt_same[h.parent]] + ([alt_extra] if alt_extra else [])
                        st, fails = repair_images(h, cl, sj, dl, alts)
                        new = cl.render()
                        for k in ("fixed", "failed", "corrupt", "alt"): summary[k] += st[k]
                        if st["fixed"] or st["failed"]:
                            notes.append(f"圖片 修復 {st['fixed']}（其中從其他來源補 {st['alt']}）、待處理 {st['failed']}"
                                         + (f"；發現損壞檔 {st['corrupt']} 處" if st["corrupt"] else ""))
                        if st["failed"] and not sj:
                            summary["nojson"].append(h.name)
                        for ident, g in fails.items():
                            G = groups.setdefault(ident, dict(cat=g["cat"], label=g["label"], count=0,
                                                              htms={}, chosen=None))
                            G["count"] += g["count"]
                            G["htms"][str(h)] = dict(count=g["count"], first=g["first"])
                        rc, rfirst = find_removed_emoji(cl)
                        if rc:
                            summary["removed"] += rc; summary["removed_htm"] += 1
                            notes.append(f"YouTube 已移除的貼圖（□）{rc} 處，無法還原")
                            G = groups.setdefault(REMOVED_IDENT, dict(
                                cat="removed", label="YouTube 已移除的貼圖（顯示為 □）", count=0, htms={}, chosen=None))
                            G["count"] += rc
                            G["htms"][str(h)] = dict(count=rc, first=rfirst)
                    except ValueError as e:
                        notes.append(f"圖片略過：{e}")
                if new != html:
                    if s["fix_backup"] and backup_htm(h):
                        notes.append(f"已備份到 {BACKUP_DIR}")
                    write_text_atomic(h, new)
                    if res and h.parent not in res_done:  # 分離 js/css 的 htm：更新同資料夾的共用檔
                        for name, data in res.items():
                            dest = h.parent / name
                            if s["fix_backup"] and dest.is_file():
                                bdir = h.parent / BACKUP_DIR
                                bdir.mkdir(exist_ok=True)
                                if not (bdir / name).exists(): shutil.copy2(dest, bdir / name)
                            dest.write_bytes(data)
                        res_done.add(h.parent)
                        notes.append("已更新 " + "、".join(res))
                q.put(f"{h.name}：" + ("，".join(notes) if notes else "無需修改"))
            q.put("—— 修復結果 ——")
            if s["fix_upgrade"]:
                q.put(f"播放器升級：{summary['up']} 個" + (f"，失敗 {len(summary['uperr'])} 個" if summary["uperr"] else ""))
            q.put(f"YouTube 備援：{summary['yt']} 個；圖片：修復 {summary['fixed']}（其他來源補 {summary['alt']}）、"
                  f"無法自動修復 {summary['failed']}；損壞檔（404 網頁等）{summary['corrupt']} 處")
            if summary["noid"]:
                q.put(f"取不到影片 ID、未加入備援（{len(summary['noid'])}）：")
                for x in summary["noid"]: q.put("  " + x)
            if summary["nojson"]:
                q.put("找不到原始 .live_chat.json，缺圖無法重抓（可手動指定）：")
                for x in summary["nojson"]: q.put("  " + x)
            if summary["skip"]:
                q.put(f"非 chat-player 的 htm，已略過：{', '.join(summary['skip'])}")
            if summary["removed"]:
                q.put(f"YouTube 已移除的貼圖（□）：{summary['removed']} 處，{summary['removed_htm']} 部影片。"
                      "直播主刪除或替換會員貼圖後，YouTube 提供的聊天室只剩「□」文字，沒有貼圖 ID 與網址，無法還原；"
                      "只有以前下載、仍保留原貼圖的 .live_chat.json 才能找回：用那份 json 重新轉換 htm")
            n_manual = sum(1 for k in groups if k != REMOVED_IDENT)
            if n_manual:
                q.put(f"有 {n_manual} 種圖片需要手動指定，請在下方清單選擇圖片後按「套用手動指定」")
        except Exception as e:
            q.put(f"修復失敗: {e}")
        finally:
            pq.put(("end",))

            def done():
                manual_groups.update(groups)
                refresh_tree()
                set_busy(False)
            ui(done)
    threading.Thread(target=work, daemon=True).start()


tree_rows = {}  # 清單列 iid -> (ident, htm 或 None)


def refresh_tree():
    opened = {tree_rows[i][0] for i in tree.get_children() if i in tree_rows and tree.item(i, "open")}
    tree.delete(*tree.get_children())
    tree_rows.clear()
    order = {"badge": 0, "member_emoji": 1, "sticker": 2, "emoji": 3, "removed": 8}
    for n, (ident, g) in enumerate(sorted(manual_groups.items(),
                                          key=lambda x: (order.get(x[1]["cat"], 9), x[1]["label"]))):
        pid = f"g{n}"
        tree_rows[pid] = (ident, None)
        tree.insert("", "end", iid=pid, open=ident in opened or len(g["htms"]) <= 3, values=(
            CAT_NAME.get(g["cat"], g["cat"]), g["label"], g["count"], f"{len(g['htms'])} 部",
            "（無法還原）" if ident == REMOVED_IDENT else Path(g["chosen"]).name if g["chosen"] else "（略過）"))
        # 子項目：用到這張圖的影片（依影片名稱排序）
        for m, (h, d) in enumerate(sorted(g["htms"].items(), key=lambda x: video_name(x[0]).lower())):
            cid = f"{pid}_{m}"
            tree_rows[cid] = (ident, h)
            tree.insert(pid, "end", iid=cid, values=("", "　" + video_name(h), d["count"],
                                                     fmt_ms(d["first"]), ""))


def selected_idents():
    """選取的列（選到影片列時視為它所屬的圖片）"""
    out = []
    for i in tree.selection():
        ident = tree_rows.get(i, (None, None))[0]
        if ident and ident not in out:
            out.append(ident)
    return out


def choose_image():
    sel = selected_idents()
    if REMOVED_IDENT in sel:
        sel.remove(REMOVED_IDENT)
        if not sel:
            return messagebox.showinfo("無法指定", "「YouTube 已移除的貼圖」在聊天室資料中只剩 □ 文字，"
                                                "無法分辨原本是哪一張貼圖，所以不能指定圖片。")
    if not sel: return messagebox.showinfo("提示", "請先在清單中選擇項目（可多選）")
    p = filedialog.askopenfilename(title="選擇替代圖片",
                                   filetypes=[("圖片", "*.png *.webp *.gif *.jpg *.jpeg *.svg *.bmp"), ("All", "*.*")])
    if not p: return
    for ident in sel:
        manual_groups[ident]["chosen"] = os.path.normpath(p)
    refresh_tree()


def clear_image():
    for ident in selected_idents():
        manual_groups[ident]["chosen"] = None
    refresh_tree()


def on_tree_double(ev):
    """雙擊圖片列 = 指定圖片；雙擊影片列 = 用本機伺服器開啟該 htm"""
    row = tree.identify_row(ev.y)
    ident, htm = tree_rows.get(row, (None, None))
    if htm:
        open_htm(htm)
        return "break"
    if ident:
        choose_image()
        return "break"


def run_apply():
    chosen = {k: g["chosen"] for k, g in manual_groups.items() if g["chosen"]}
    if not chosen: return messagebox.showinfo("提示", "清單中沒有已指定圖片的項目")
    s = snap()
    htms = sorted({h for k in chosen for h in manual_groups[k]["htms"]})
    set_busy(True)

    def work():
        try:
            for h in htms:
                try:
                    html = read_text(h)
                    cl = ChatLines(html)
                    n = apply_manual(h, cl, chosen)
                    new = cl.render()
                    if new != html:
                        if s["fix_backup"]: backup_htm(h)
                        write_text_atomic(h, new)
                    q.put(f"{Path(h).name}：套用 {n} 處")
                except Exception as e:
                    q.put(f"{Path(h).name} 套用失敗: {e}")
            q.put("手動指定已套用")

            def done():
                for k in chosen: manual_groups.pop(k, None)
                refresh_tree()
                set_busy(False)
            ui(done)
        except Exception as e:
            q.put(f"套用失敗: {e}")
            ui(lambda: set_busy(False))
    threading.Thread(target=work, daemon=True).start()


def copy_cmd():
    root.clipboard_clear(); root.clipboard_append(v_prev.get())


entries = {}  # 欄位 key -> Entry，供拖曳放到特定欄位


def add_row(parent, label, key, buttons, width=60, hint=None):
    r = nxt(parent)
    ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", padx=6, pady=(4, 0))
    e = ttk.Entry(parent, textvariable=V[key], width=width)
    e.grid(row=r, column=1, sticky="ew", pady=(4, 0))
    entries[key] = e
    f = ttk.Frame(parent); f.grid(row=r, column=2, padx=6, sticky="w")
    bs = [ttk.Button(f, text=t, command=c) for t, c in buttons]
    for b in bs: b.pack(side="left", padx=(0, 4))
    if hint:
        h = tk.Label(parent, text=hint, fg="#777777", font=("", 8), justify="left",
                     anchor="w", wraplength=480)
        h.grid(row=nxt(parent), column=1, sticky="w")
    return e, bs


def add_checks(parent, items):
    f = ttk.Frame(parent); f.grid(row=nxt(parent), column=1, sticky="w", pady=4)
    for text, key in items:
        ttk.Checkbutton(f, text=text, variable=V[key]).pack(anchor="w")


# ---- 共用：主程式 ----
top = ttk.Frame(root); top.grid(row=0, column=0, sticky="ew", pady=(4, 0))
top.columnconfigure(1, weight=1)
_, (_, b_dl, b_ver) = add_row(top, "主程式 chatplayer.exe", "exe",
        [("選擇", lambda: pick("exe", "file", [("exe", "*.exe"), ("All", "*.*")])),
         ("下載最新版", download_exe), ("版本", show_version)])
_, (_, b_ytu, _) = add_row(top, "yt-dlp", "ytdlp",
        [("選擇", lambda: pick("ytdlp", "file", [("exe", "*.exe"), ("All", "*.*")])),
         ("下載／更新", ytdlp_update), ("版本", ytdlp_version)])
_, (_, b_dnu, _) = add_row(top, "deno（JS 執行環境）", "deno",
        [("選擇", lambda: pick("deno", "file", [("exe", "*.exe"), ("All", "*.*")])),
         ("下載／更新", deno_update), ("版本", deno_version)])
tool_lbl = tk.Label(top, fg="#777777", font=("", 8), anchor="w", justify="left")
tool_lbl.grid(row=nxt(top), column=1, sticky="w")
r = nxt(top)
ttk.Label(top, text="本程式（GUI）").grid(row=r, column=0, sticky="w", padx=6, pady=(4, 0))
ttk.Label(top, text=f"目前版本 {VERSION}").grid(row=r, column=1, sticky="w", pady=(4, 0))
gf = ttk.Frame(top); gf.grid(row=r, column=2, padx=6, sticky="w")
b_gui = ttk.Button(gf, text="檢查更新", command=check_gui_update); b_gui.pack(side="left", padx=(0, 4))
ttk.Button(gf, text="發布頁", command=lambda: webbrowser.open(GUI_RELEASES)).pack(side="left", padx=(0, 4))

pb_frame = ttk.Frame(top)
pb_frame.grid(row=nxt(top), column=1, sticky="ew", pady=(2, 0))
pb_frame.columnconfigure(0, weight=1)
pb = ttk.Progressbar(pb_frame, mode="determinate")
pb.grid(row=0, column=0, sticky="ew")
pb_lbl = ttk.Label(pb_frame, width=26, anchor="w")
pb_lbl.grid(row=0, column=1, padx=(6, 0))
pb_frame.grid_remove()

nb = ttk.Notebook(root); nb.grid(row=1, column=0, sticky="ew", padx=6, pady=4)
tab_fetch, tab_conv, tab_chat, tab_fix, tab_play = (ttk.Frame(nb, padding=4) for _ in range(5))
nb.add(tab_fetch, text="抓聊天室")
nb.add(tab_conv, text="轉換"); nb.add(tab_chat, text="純聊天室"); nb.add(tab_fix, text="修復"); nb.add(tab_play, text="播放")
for f in (tab_fetch, tab_conv, tab_chat, tab_fix, tab_play):
    f.columnconfigure(1, weight=1)

# ---- 抓聊天室 ----
add_row(tab_fetch, "影片檔 / 資料夾", "fetch_target",
        [("檔案", lambda: pick("fetch_target", "file", [("影片", " ".join("*" + e for e in sorted(FETCH_EXTS))), ("All", "*.*")])),
         ("資料夾", lambda: pick("fetch_target", "dir"))],
        hint="依影片檔名中的 11 碼 ID 下載聊天室，存成「影片檔名.live_chat.json」；已有聊天室的會略過")
e_fetch_vid, _ = add_row(tab_fetch, "影片網址或 ID", "fetch_vid", [],
        hint="留空 = 從檔名取 11 碼影片 ID；單一檔案時可貼上 YouTube 網址或 ID")
add_checks(tab_fetch, [("包含子資料夾", "fetch_recursive"), ("Dry-run（只預覽指令，不下載）", "fetch_dry"),
                       ("完成後自動轉換成 htm（沿用「轉換」分頁設定；要先分類影片的話先不要勾）", "fetch_convert")])
cf = ttk.Labelframe(tab_fetch, text="Cookies（會員限定影片需要）")
cf.grid(row=nxt(tab_fetch), column=0, columnspan=3, sticky="ew", padx=6, pady=4)
cf.columnconfigure(1, weight=1)
rf = ttk.Frame(cf); rf.grid(row=0, column=0, columnspan=3, sticky="w", padx=6, pady=(4, 2))
for val, text in COOKIE_SOURCES.items():
    ttk.Radiobutton(rf, text=text, value=val, variable=V["cookie_source"],
                    command=update_cookie_ui).pack(side="left", padx=(0, 8))
cb_browser = ttk.Combobox(rf, textvariable=V["cookie_browser"], values=BROWSERS, state="readonly", width=10)
cb_browser.pack(side="left")
cb_browser.bind("<<ComboboxSelected>>", update_cookie_ui)
_rows[cf] = 1
e_cookie, b_cookie = add_row(cf, "cookies 檔案", "cookie_file",
        [("選擇", lambda: pick("cookie_file", "file", [("cookies", "*.txt"), ("All", "*.*")]))],
        hint="留空 = 本程式同資料夾的 cookies.txt（Netscape 格式）")
chk_cookie_auto = ttk.Checkbutton(cf, text="只在偵測到需要登入／會員限定時才套用（取消勾選 = 每部都套用）",
                                  variable=V["cookie_auto"], command=update_cookie_ui)
chk_cookie_auto.grid(row=nxt(cf), column=0, columnspan=3, sticky="w", padx=6)
cookie_lbl = tk.Label(cf, fg="#777777", font=("", 8), anchor="w", justify="left", wraplength=560)
cookie_lbl.grid(row=nxt(cf), column=0, columnspan=3, sticky="w", padx=6, pady=(0, 4))
ff = ttk.Frame(tab_fetch); ff.grid(row=nxt(tab_fetch), column=1, pady=8)
btn_fetch = ttk.Button(ff, text="開始抓取", command=run_fetch); btn_fetch.pack(side="left", padx=(0, 8))
btn_fstop = ttk.Button(ff, text="停止", command=stop_fetch, state="disabled"); btn_fstop.pack(side="left", padx=(0, 8))
btn_fretry = ttk.Button(ff, text="重抓失敗項目", command=retry_fetch, state="disabled"); btn_fretry.pack(side="left")
fetch_single_ws = (e_fetch_vid,)

# ---- 轉換 ----
add_row(tab_conv, "影片檔 / 資料夾", "target",
        [("檔案", pick_target_file), ("資料夾", pick_target_dir)])
e_json, b_json = add_row(tab_conv, "chat json (-chat-json)", "chat_json",
        [("選擇", lambda: pick("chat_json", "file", [("json", "*.json"), ("All", "*.*")]))],
        hint="留空 = 先找同檔名的 .live_chat.json，找不到再用 11 碼影片 ID 比對")
e_set, b_set = add_row(tab_conv, "時間軸 txt (-set-list)", "set_list",
        [("選擇", lambda: pick("set_list", "file", [("txt", "*.txt"), ("All", "*.*")]))])
add_row(tab_conv, "輸出目錄 (-out-dir)", "out_dir", [("選擇", lambda: pick("out_dir", "dir"))],
        hint="留空 = 預設為影片檔同目錄（不建議修改）")
add_row(tab_conv, "輸出檔名 (-output)", "output", [],
        hint="留空 = 預設與影片檔同檔名（副檔名為 .htm）")
add_row(tab_conv, "時間偏移秒 (-offset)", "offset", [], width=12,
        hint="使用場景範例：\n"
             "負數，例如 -offset -15959：在直播開始前 15959 秒就開始抓 live_chat.json\n"
             "正數：在直播開始後才開始抓 live_chat.json")

add_checks(tab_conv, [("強制深色 -force-dark", "dark"), ("不下載貼圖 -no-download-pic", "no_pic"),
                      ("分離 js/css -split-res", "split"), ("完成後開啟輸出資料夾", "open_after"),
                      ("影片與聊天室也用 11 碼 ID 比對", "id_match"),
                      ("加入 YouTube 備援（播放時找不到影片就改用 YouTube 嵌入）", "yt_fallback"),
                      ("套用顯示修正（滿版、直式影片、徽章大小；chat-player 1.2.0 起已內建，會自動略過）", "disp_fix")])

r = nxt(tab_conv)
ttk.Label(tab_conv, text="指令預覽").grid(row=r, column=0, sticky="nw", padx=6)
prev = tk.Label(tab_conv, textvariable=v_prev, justify="left", anchor="w",
                wraplength=480, relief="sunken", bg="white")
prev.grid(row=r, column=1, sticky="ew", pady=2)
ttk.Button(tab_conv, text="複製", command=copy_cmd).grid(row=r, column=2, padx=6, sticky="nw")
prev.bind("<Configure>", lambda e: prev.configure(wraplength=max(100, e.width - 8)))

btn_run = ttk.Button(tab_conv, text="開始轉換", command=run)
btn_run.grid(row=nxt(tab_conv), column=1, pady=8)

# ---- 純聊天室 ----
add_row(tab_chat, "聊天室 json / 資料夾", "chat_target",
        [("檔案", lambda: pick("chat_target", "file", [("live chat", "*" + LC), ("All", "*.*")])),
         ("資料夾", lambda: pick("chat_target", "dir"))],
        hint=f"資料夾模式會處理所有 {LC}；htm 輸出在 json 旁邊（檔名 = json 去掉 {LC} 再加 .htm）")
e_chat_vid, _ = add_row(tab_chat, "影片網址或 ID", "chat_vid", [],
        hint="留空 = 從檔名取 11 碼影片 ID；單一檔案時可貼上 YouTube 網址或 ID")
tk.Label(tab_chat, text="時間偏移、深色、不下載貼圖、分離 js/css、完成後開啟資料夾、顯示修正 沿用「轉換」分頁的設定",
         fg="#777777", font=("", 8)).grid(row=nxt(tab_chat), column=1, sticky="w")
btn_chat = ttk.Button(tab_chat, text="產生 htm", command=run_chat)
btn_chat.grid(row=nxt(tab_chat), column=1, pady=8)
chat_single_ws = (e_chat_vid,)

# ---- 修復 ----
add_row(tab_fix, "htm 檔案 / 資料夾", "fix_target",
        [("檔案", lambda: pick("fix_target", "file", [("htm", "*.htm *.html"), ("All", "*.*")])),
         ("資料夾", lambda: pick("fix_target", "dir"))])
e_fix_json, b_fix_json = add_row(tab_fix, "原始聊天室 json", "fix_json",
        [("選擇", lambda: pick("fix_json", "file", [("json", "*.json"), ("All", "*.*")]))],
        hint="重抓缺失圖片需要原始 json；留空 = 自動找同檔名或 11 碼 ID 相同的 .live_chat.json")
e_fix_vid, _ = add_row(tab_fix, "影片網址或 ID", "fix_vid", [],
        hint="留空 = 從 htm 標題或檔名取 11 碼影片 ID（資料夾模式取不到的會略過並列出）")
add_row(tab_fix, "補圖搜尋資料夾", "fix_alt_dir", [("選擇", lambda: pick("fix_alt_dir", "dir"))],
        hint="原網址抓不到的會員貼圖／徽章，會先找 htm 同資料夾的其他 htm 與 .live_chat.json；\n"
             "可再指定一個資料夾（含子資料夾，例如同頻道較新的錄影）一併搜尋，留空 = 只找同資料夾")
add_row(tab_fix, "時間偏移秒", "fix_offset", [], width=12,
        hint="0 = 不調整。舊版（v1.0.5 前）用負數 -offset 產生、或用了 -no-download-pic 時偏移沒有生效，可在這裡補上。\n"
             "會累加在現有時間上（低於 0 視為 0），累計值記錄在 htm 內並顯示在紀錄中，請勿重複套用")
r = nxt(tab_fix)
ttk.Label(tab_fix, text="升級後配色").grid(row=r, column=0, sticky="w", padx=6, pady=(4, 0))
ttk.Combobox(tab_fix, textvariable=V["fix_theme"], values=list(THEMES), state="readonly",
             width=10).grid(row=r, column=1, sticky="w", pady=(4, 0))
add_checks(tab_fix, [("升級播放器到目前 chatplayer.exe 的版本（套用 v1.0.3～v1.1.1 的修正，保留影片、聊天室與時間軸）", "fix_upgrade"),
                     ("套用顯示修正（滿版、直式影片、徽章大小；chat-player 1.2.0 起已內建，會自動略過）", "disp_fix"),
                     ("加入 / 更新 YouTube 備援", "fix_yt"),
                     ("修復缺失圖片（自動重抓）", "fix_img"),
                     (f"修改前備份原 htm（存到 htm 旁的「{BACKUP_DIR}」資料夾，已有備份不覆蓋）", "fix_backup")])
btn_fix = ttk.Button(tab_fix, text="掃描並修復", command=run_fix)
btn_fix.grid(row=nxt(tab_fix), column=1, pady=(6, 4))
fix_single_ws = (e_fix_json, e_fix_vid) + tuple(b_fix_json)

r = nxt(tab_fix)
tk.Label(tab_fix, text="無法自動修復的圖片：展開可看用在哪些影片與首次出現時間（雙擊影片可直接開啟）；"
                       "可多選後指定同一張，未指定的維持原狀",
         fg="#777777", font=("", 8)).grid(row=r, column=0, columnspan=3, sticky="w", padx=6)
r = nxt(tab_fix)
tf = ttk.Frame(tab_fix); tf.grid(row=r, column=0, columnspan=3, sticky="nsew", padx=6)
tf.columnconfigure(0, weight=1)
cols = ("cat", "name", "count", "files", "chosen")
tree = ttk.Treeview(tf, columns=cols, show="tree headings", height=8)
tree.column("#0", width=22, stretch=False)
for c, text, w in zip(cols, ("類型", "名稱／影片", "次數", "影片數／首次出現", "指定圖片"), (75, 260, 45, 105, 160)):
    tree.heading(c, text=text); tree.column(c, width=w, stretch=c in ("name", "chosen"))
tree.grid(row=0, column=0, sticky="nsew")
sb = ttk.Scrollbar(tf, orient="vertical", command=tree.yview); sb.grid(row=0, column=1, sticky="ns")
tree.configure(yscrollcommand=sb.set)
tree.bind("<Double-1>", on_tree_double)
bf = ttk.Frame(tab_fix); bf.grid(row=nxt(tab_fix), column=0, columnspan=3, sticky="e", padx=6, pady=4)
ttk.Button(bf, text="指定圖片…", command=choose_image).pack(side="left", padx=(0, 4))
ttk.Button(bf, text="清除指定", command=clear_image).pack(side="left", padx=(0, 4))
btn_apply = ttk.Button(bf, text="套用手動指定", command=run_apply)
btn_apply.pack(side="left")

# ---- 播放 ----
add_row(tab_play, "htm 檔案", "play_target",
        [("選擇", lambda: pick("play_target", "file", [("htm", "*.htm *.html"), ("All", "*.*")]))])
add_row(tab_play, "伺服器埠號", "srv_port", [], width=8,
        hint="建議固定不變：瀏覽器記住的滿版、聊天室寬度等設定是跟著 127.0.0.1:埠號 這個網址記錄的")
r = nxt(tab_play)
pf = ttk.Frame(tab_play); pf.grid(row=r, column=1, sticky="w", pady=8)
ttk.Button(pf, text="用本機伺服器開啟",
           command=lambda: open_htm(V["play_target"].get()) if V["play_target"].get()
           else messagebox.showinfo("提示", "請先選擇 htm 檔案")).pack(side="left", padx=(0, 6))
ttk.Button(pf, text="停止伺服器", command=stop_server).pack(side="left", padx=(0, 10))
srv_lbl = ttk.Label(pf, text="未啟動", foreground="#777777"); srv_lbl.pack(side="left")
tk.Label(tab_play, justify="left", anchor="w", fg="#777777", font=("", 8), wraplength=560, text=(
    "直接雙擊 htm（file://）時，YouTube 嵌入會出現錯誤 153；用本機伺服器開啟就能正常播放，本機影片也照常播放。\n"
    "伺服器只接受本機連線，只開放開啟過的 htm 所在資料夾；關閉本程式即停止。\n"
    "想雙擊 htm 就自動用伺服器開啟：對 .htm 按右鍵 → 開啟檔案 → 選擇其他應用程式 → 選本程式 exe → 一律使用。"
    )).grid(row=nxt(tab_play), column=0, columnspan=3, sticky="w", padx=6)

# ---- 紀錄 ----
txt = tk.Text(root, height=12, state="disabled", wrap="word")
txt.grid(row=2, column=0, sticky="nsew", padx=6, pady=(0, 2))
root.rowconfigure(2, weight=1)
lbf = ttk.Frame(root); lbf.grid(row=3, column=0, sticky="e", padx=6, pady=(0, 6))
ttk.Button(lbf, text="匯出紀錄…", command=export_log).pack(side="left", padx=(0, 4))
ttk.Button(lbf, text="清除紀錄", command=clear_log).pack(side="left")

for k in ("exe", "target", "chat_json", "set_list", "out_dir", "output", "offset",
          "no_pic", "split", "dark", "id_match"):
    V[k].trace_add("write", refresh)
V["target"].trace_add("write", on_target_change)
for k in ("chat_target", "fix_target", "fetch_target"):
    V[k].trace_add("write", refresh_tabs)
for k in ("ytdlp", "deno"):
    V[k].trace_add("write", update_tool_status)
V["cookie_file"].trace_add("write", update_cookie_ui)
auto_detect_tools(); update_tool_status(); update_cookie_ui()
if fetch_migrated:
    log(f"已匯入舊版聊天室補下載工具的設定（{OLD_FETCH_CFG.name}）")
if cfg_err:
    log(f"設定檔讀取失敗，已改用預設值（原檔改名為 {CFG.name}.bad）: {cfg_err}")


# ---- 拖曳加入檔案 ----
# 放到某個欄位上 = 填入該欄位；放到視窗其他地方 = 依目前分頁與檔案類型自動判斷
PATH_KEYS = ("exe", "ytdlp", "deno", "fetch_target", "cookie_file", "target", "chat_json", "set_list", "out_dir", "chat_target", "play_target",
             "fix_target", "fix_json", "fix_alt_dir")


def drop_paths(ev):
    return [os.path.normpath(p) for p in root.tk.splitlist(ev.data)]


def classify_drop(tab, p):
    P = Path(p); n = P.name.lower()
    if n.endswith(".exe"):
        return "ytdlp" if "yt-dlp" in n or "yt_dlp" in n else "deno" if n.startswith("deno") else "exe"
    if tab is tab_fetch:
        if P.is_dir() or P.suffix.lower() in FETCH_EXTS: return "fetch_target"
        if n.endswith(".txt"): return "cookie_file"
    elif tab is tab_conv:
        if P.is_dir() or n.endswith(VIDEO_EXT + (".mkv",)): return "target"
        if n.endswith(".json"): return "chat_json"
        if n.endswith(".txt"): return "set_list"
    elif tab is tab_chat:
        if P.is_dir() or n.endswith(".json"): return "chat_target"
    elif tab is tab_play:
        if n.endswith((".htm", ".html")): return "play_target"
    elif tab is tab_fix:
        if P.is_dir() or n.endswith((".htm", ".html")): return "fix_target"
        if n.endswith(".json"): return "fix_json"
    return None


def keep_dropped_match():
    """同時拖入影片與 json／時間軸時，不要讓自動配對蓋掉拖入的檔案"""
    if _rematch["job"]:
        root.after_cancel(_rematch["job"]); _rematch["job"] = None
    _rematch["last"] = V["target"].get()


def on_drop_entry(key):
    def h(ev):
        ps = drop_paths(ev)
        if ps:
            if len(ps) > 1:
                log(f"此欄位只能放一個，已使用：{Path(ps[0]).name}")
            V[key].set(ps[0])
        return ev.action
    return h


def on_drop_window(ev):
    tab = root.nametowidget(nb.select())
    used, skipped = {}, []
    for p in drop_paths(ev):
        k = classify_drop(tab, p)
        if k and k not in used:
            used[k] = p
        else:
            skipped.append(Path(p).name)
    for k in sorted(used, key=lambda k: k != "target"):  # 先填影片，再填 json／時間軸
        V[k].set(used[k])
    if "target" in used and ({"chat_json", "set_list"} & set(used)):
        keep_dropped_match()
    if used:
        log("拖入：" + "、".join(f"{Path(p).name}" for p in used.values()))
    if skipped:
        log("無法辨識或重複、已略過：" + "、".join(skipped))
    return ev.action


if HAS_DND:
    for w in (root, nb, tab_fetch, tab_conv, tab_chat, tab_fix, tab_play, txt):
        w.drop_target_register(DND_FILES)
        w.dnd_bind("<<Drop>>", on_drop_window)
    for k in PATH_KEYS:
        if k in entries:
            entries[k].drop_target_register(DND_FILES)
            entries[k].dnd_bind("<<Drop>>", on_drop_entry(k))
    log("可直接把檔案或資料夾拖進視窗：放到欄位上填入該欄位，放到其他地方依目前分頁自動判斷")
refresh(); refresh_tabs(); poll()
cleanup_update_helpers()
if UPDATED_ARG in sys.argv[1:]:
    log(f"已更新到 {VERSION}")
root.protocol("WM_DELETE_WINDOW", on_close)
if ARG_HTM:  # 雙擊 htm（檔案關聯）啟動：直接用伺服器開啟，視窗縮到工作列
    nb.select(tab_play)
    root.after(200, lambda: open_htm(ARG_HTM))
    root.after(400, root.iconify)
root.mainloop()
