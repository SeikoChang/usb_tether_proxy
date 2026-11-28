# USB Tether Proxy (iPhone ↔ macOS)

一個零第三方依賴、純 Python 標準庫實作的雙端非同步代理專案（相容 **Python 3.8+**）。透過 USB 連接線將 macOS 的網路流量轉發至 iPhone 本機通道，藉此降低無線熱點發熱、提升連線穩定度，並將流量封裝為手機本機 App 請求。

---

## 系統架構

```text
┌─────────────────── macOS ───────────────────┐        USB 實體連線        ┌────────────── iPhone (iOS) ──────────────┐
│                                             │       (172.20.10.x)        │                                          │
│  [瀏覽器 / 系統 App]                         │                            │  [a-Shell / Pythonista 3]                │
│         │ (自動設定系統 HTTP/HTTPS 代理)      │                            │         │                                │
│         ▼                                   │                            │         ▼                                │
│  mac/run_mac.py (127.0.0.1:8080)            │ ── RFC 1929 帳密驗證 ──▶   │  iphone/run_iphone.py (0.0.0.0:1080)     │
│  • 支援 HTTP 明文與 HTTPS CONNECT 隧道        │ ──遠端 DNS 解析 (0x03)──▶   │  • 驗證通過後由手機本機發起外部連線        │
│  • 異常中斷自動還原 macOS 網路設定            │                            │  • 即時顯示活躍連線數與上下行網速         │
└─────────────────────────────────────────────┘                            └──────────────────────────────────────────┘
```

### 核心特性
* **零外部套件依賴**：完全基於 Python 標準庫（`asyncio`、`socket`、`struct`、`logging`、`unittest`），無需 `pip install`。
* **雙端安全驗證**：實作標準 RFC 1928 / RFC 1929 SOCKS5 帳號密碼驗證，防止同一區域網路內的未授權設備連入。
* **防崩潰系統代理管理（macOS）**：自動偵測 `iPhone USB` 網路介面並套用代理；透過 `atexit` 與 `signal` 攔截机制，無論正常退出或異常終止皆自動還原網路設定。
* **單行即時網速監控（iOS）**：自訂 `SingleLineStatusHandler`，在不干擾標準 `logging` 輸出的前提下動態刷新即時上下行速度。
* **低延遲優化**：全鏈路啟用 `TCP_NODELAY`（停用 Nagle 演算法）並支援遠端 DNS 解析，降低行動網路延遲。

---

## 環境需求

* **Python 版本**：`Python 3.8` 或更高版本
* **iPhone 端**：iOS 裝置 + 支援 Python 的終端機 App（推薦免費開源的 **a-Shell** 或 **Pythonista 3**）
* **Mac 端**：macOS（內建 `networksetup` 指令與 Python 3.8+）
* **硬體連接**：USB-C 或 Lightning 原廠認證傳輸線（建議直連 Mac 機身連接埠，避免透過 USB Hub）

---

## 專案目錄結構

```text
usb_tether_proxy/
├── iphone/
│   ├── socks5_core.py          # iPhone SOCKS5 核心伺服器與自訂日誌 Handler
│   └── run_iphone.py           # iPhone CLI 啟動進入點
├── mac/
│   ├── bridge_core.py          # Mac HTTP-to-SOCKS5 橋接與系統代理管理器
│   └── run_mac.py              # Mac CLI 啟動進入點
├── tests/
│   ├── test_socks5_server.py   # iPhone 端非同步協定與認證單元測試
│   └── test_mac_bridge.py      # Mac 端 URL 解析、系統偵測與端到端整合測試
└── README.md
```

---

## 快速開始

### 第一步：建立實體 USB 連線
1. 在 iPhone「設定」中**徹底關閉 Wi-Fi 與藍牙**（避免干擾或誤連無線橋接）。
2. 使用傳輸線將 iPhone 連接至 Mac，並開啟 iPhone「設定」＞「個人熱點」（若彈出提示請選擇「僅限 USB」）。
3. 確認 Mac「系統設定」＞「網路」中已出現 **`iPhone USB`** 且顯示綠燈已連線（預設閘道器通常為 `172.20.10.1`）。

### 第二步：啟動 iPhone 端 SOCKS5 伺服器
1. 將 `iphone/` 資料夾傳送至 iPhone 的 **a-Shell** 目錄中（可透過 AirDrop 傳送至「檔案」App 的 `a-Shell` 資料夾）。
2. 開啟 a-Shell，輸入保活指令避免螢幕鎖定後斷線：
   ```bash
   keepalive
   ```
3. 啟動伺服器（建議自訂帳號密碼）：
   ```bash
   python3 iphone/run_iphone.py --port 1080 --user myuser --password mypass
   ```

### 第三步：啟動 Mac 端橋接器
在 Mac 終端機執行以下指令（帳密需與 iPhone 端一致）：
```bash
python3 mac/run_mac.py --user myuser --password mypass
```
啟動後程式會自動完成連線預檢（Pre-flight Check）並開啟 Mac 系統代理。
* **停止使用**：在 Mac 終端機按下 **`Ctrl + C`**，程式會自動關閉系統代理並還原網路設定。

---

## CLI 參數說明

### iPhone 端 (`iphone/run_iphone.py`)

| 參數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `--host` | `0.0.0.0` | 監聽位址（必須為 `0.0.0.0` 才能接收 USB 網卡連線） |
| `--port` | `1080` | 監聽埠號（iOS 非越獄環境必須大於 `1024`） |
| `--user` | `admin` | SOCKS5 驗證帳號 |
| `--password` | `password123` | SOCKS5 驗證密碼 |
| `--no-monitor` | `False` | 停用底部即時網速狀態列 |
| `--log-level` | `INFO` | 日誌等級（`DEBUG` / `INFO` / `WARNING` / `ERROR`） |

### Mac 端 (`mac/run_mac.py`)

| 參數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `--local-host` | `127.0.0.1` | Mac 本機 HTTP 代理監聽位址 |
| `--local-port` | `8080` | Mac 本機 HTTP 代理監聽埠號 |
| `--iphone-ip` | `172.20.10.1` | iPhone USB 熱點閘道器 IP 位址 |
| `--iphone-port` | `1080` | iPhone 端 SOCKS5 伺服器埠號 |
| `--user` | `admin` | SOCKS5 驗證帳號（需與 iPhone 一致） |
| `--password` | `password123` | SOCKS5 驗證密碼（需與 iPhone 一致） |
| `--service` | 自動偵測 | 手動指定 macOS 網路介面名稱（例如 `"iPhone USB 2"`） |
| `--no-auto-proxy` | `False` | 僅啟動本機代理，不自動修改 macOS 系統網路設定 |
| `--log-level` | `INFO` | 日誌等級（`DEBUG` / `INFO` / `WARNING` / `ERROR`） |

---

## 執行單元測試與整合測試

本專案內建完整的非同步單元測試與模擬全鏈路整合測試，無需連接真實手機即可在 Mac 上驗證功能：

```bash
# 在專案根目錄執行全部測試
python3 -m unittest discover -s tests -v
```

測試涵蓋範圍：
* RFC 1929 帳號密碼驗證成功與拒絕機制
* SOCKS5 TCP `CONNECT` 雙向資料轉發與流量統計
* HTTP 明文與 HTTPS `CONNECT` 目標網址解析
* macOS `networksetup` 網路服務名稱自動偵測（Mock 測試）
* `Mac Bridge → iPhone SOCKS5 → Target Server` 端到端全鏈路整合測試

---

## 常見問題排查 (Troubleshooting)

1. **Mac 提示找不到 `iPhone USB` 介面**
   * 在 Mac 終端機執行 `networksetup -listallnetworkservices` 查看實際介面名稱（例如 `iPhone USB 2`），並透過 `--service "iPhone USB 2"` 參數指定。
2. **Pre-flight check 顯示無法連線至 `172.20.10.1:1080`**
   * 確認 iPhone 端 `run_iphone.py` 已啟動且未進入休眠。
   * 確認 Mac 網路設定中 `iPhone USB` 的「路由器」IP 是否為 `172.20.10.1`，若不同請透過 `--iphone-ip` 指定。
3. **終端機指令（curl / brew / git）也需要走代理**
   * 在需要使用的終端機視窗執行：
     ```bash
     export http_proxy=http://127.0.0.1:8080 https_proxy=http://127.0.0.1:8080
     ```
