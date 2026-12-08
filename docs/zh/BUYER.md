# 查價購買儀表板（poe2-buyer）

在遊戲中指著裝備按熱鍵 → 副螢幕的本機網頁顯示詞綴 → 勾選規格 → 搜尋官方交易站 → 傳送到賣家藏身處購買。
另有「想買清單」，新上架時以瀏覽器通知＋提示音提醒。

## 運作方式

| 環節 | 做法 |
| --- | --- |
| 讀裝備 | 熱鍵（預設 F2，可錄製任意按鍵；也可用滑鼠側鍵或 Alt+左鍵）→ 送出遊戲自己的 Ctrl+Alt+C → 讀剪貼簿 → 還原剪貼簿。與 Awakened PoE Trade / Exiled Exchange 2 相同，不讀記憶體、不攔截封包。只在前景視窗是「Path of Exile 2」時反應。 |
| 解析 | poe2brain 既有的剪貼簿解析器＋EE2 詞綴資料，支援英文與繁中客戶端（繁中詞綴用 EE2 的 cmn-Hant 對照轉成交易站 stat id）。 |
| 搜尋 | `POST /api/trade2/search` + `GET /api/trade2/fetch`，全部經過 GGGRateLimiter：讀交易站回的 `X-Rate-Limit-*` / `Retry-After` 標頭自動等待；遇到 429 直接停下並顯示要等幾秒，不重試轟炸。 |
| 傳送 | 兩種模式（設定裡切換）：<br>• **直送**（預設）：按「傳送到藏身處」就由儀表板送出交易站自己的 Travel 請求（`POST /api/trade2/whisper {token}`），角色直接在遊戲中傳送。需要 POESESSID；沒填或失效時會改開官方頁面。<br>• **官方網頁**：開這筆搜尋的官方交易站頁面，你在那裡按 Travel to Hideout。<br>每筆結果和結果標題列都有「官方搜尋結果 ↗」按鈕，可直接開官方交易站的同一個搜尋。 |
| 想買清單 | • **定期搜尋**：每 N 秒（最少 60）重跑一次搜尋，找出新出現的物品，不需登入。<br>• **live search**：交易站的即時 websocket，需要 POESESSID，同時上限 20 條。PoE2 的訊息格式沒有公開文件，1.0 開服後要先用一條測試。 |

## 安裝（Windows）

```powershell
cd E:\VS_Code\Project\AI_Learn\POE2_AI\poe2brain
uv sync --extra buyer
uv run poe2-buyer --server tw   # 台服；國際服用 --server intl。會開 http://127.0.0.1:8780/
```

參數：`--server tw|intl`（台服 pathofexile.tw／國際服 www.pathofexile.com，帳號與 POESESSID 各自獨立）、`--league "聯盟名"`、`--port 8780`、`--no-hotkey`（只用貼上）、`--no-browser`。

遊戲請用「視窗化全螢幕」，熱鍵才收得到。

## POESESSID

只有「直送傳送」和「live search」需要。存放位置：Windows 認證管理員（keyring），沒有 keyring 時存在 `%APPDATA%\poe2brain-buyer\secret.json`。
只會以 Cookie 送到 www.pathofexile.com，API 永遠不回傳它的值（只顯示「已設定」）。
它等同登入狀態，不要給別人；登出網站或改密碼會讓它失效。

## 已知事實（2026-12-04 查證）

- 交易站 API 沒有官方文件，GGG 可能隨時改格式。
- 2026-11-26 第三方工具 poe-waytrade 回報一名使用者帳號因其「從工具內 Travel to Hideout」功能被鎖，該工具已移除此功能（[PR #71](https://github.com/Maselkov/poe-waytrade/pull/71)）。另一個工具 woke-poe-trade 仍提供類似功能（[PR #674](https://github.com/guybnd/woke-poe-trade/pull/674)）。
- `hideout_token` 約 5 分鐘過期；過期要重新搜尋。熱門賣家會回「需要再確認」，按第二次會帶 `continue: true`。

## 本機安全

伺服器只綁 127.0.0.1，並拒絕 Host / Origin 不是本儀表板的請求（其他網頁無法操控它）。
資料都在 `%APPDATA%\poe2brain-buyer\`：`settings.json`、`wishlist.json`。

## 資料來源與授權

繁中詞綴/物品對照由 `scripts/build_buyer_zh_tw_stats.py` 從 Exiled-Exchange-2（MIT）產生。


## 匯入流派（PoB2）

人物抗性列左邊的「匯入流派」：貼上 PoB2 分享碼、pobb.in 或 poe.ninja 角色連結，用 poe2brain 的無頭 PoB2 讀進來。

- 抗性：帶入 PoB2 算出的火／冰／電／混抗（含溢出），之後比較時照這個算缺口。
- 裝備：武器、副手、頭、胸、手、鞋、項鍊、兩個戒指、腰帶都設為「目前的裝備」（含 PoB2 算出的護甲／閃避／護盾與武器 DPS）。珠寶不動。
- 需要先裝 PoB2 執行環境（一次）：`uv run poe2 bootstrap pob2`。沒裝時按匯入會提示這個指令。

## 從遊戲建立人物（台服適用）

PoB2 的帳號匯入只支援國際服，所以台服角色用這個：

1. 按「從遊戲建立」，選職業、昇華、等級，按「開始」（會用 PoB2 建一個空白人物，並勾起「讀到裝備自動放入」）。
2. 遊戲裡打開裝備欄，滑鼠逐一指著每格裝備按熱鍵。武器放武器格；盾／法器／箭袋放副手；戒指依序放戒指 1、2。上方會顯示「裝備 n/10」。
3. 每件會翻成英文交給 PoB2，生命／護盾即時更新。按「匯出 PoB2 碼」可以拿到分享碼（自動複製），貼到 PoB2 或 PoeCharm 繼續配天賦。

限制：天賦樹和技能寶石無法從遊戲複製，所以 PoB2 只算裝備；DPS 不準，抗性請照遊戲角色面板填。

### 裝備從遊戲、天賦從 PoB2 碼

「匯入流派」勾選「保留我從遊戲讀的裝備」：只用分享碼裡的天賦樹、技能寶石（和職業／等級），身上 10 格換成你用熱鍵讀進來的裝備（沒讀的格子會清空）。合成後 PoB2 算出的抗性會更新到「人物目前抗性」，DPS 也有意義了。

台服目前讀不到 POE2 整個角色（2026-12-04 實測：角色清單接口只列 POE1、`/api/character/poe2` 需 OAuth），所以這是台服最完整的做法。

## 登入（自動取得 POESESSID）

右上的登入狀態（或失效時的紅色提示、設定裡「用登入視窗取得」）會開一個小視窗顯示官方登入頁。在裡面登入後，視窗自動關閉，儀表板會先向官網確認這是有效登入才存起來（keyring）。

- 視窗用 Windows 內建的 Edge WebView2（套件 pywebview，`uv sync --extra buyer` 會裝）。視窗有自己的瀏覽器資料夾（`%APPDATA%\poe2brain-buyer\login-webview`），之後過期通常按一下就好。
- 儀表板啟動時與每 20 分鐘檢查一次登入（看 `/my-account`：有帳號頁＝已登入、被導到 /login＝未登入／失效；`character-window` 對訪客也回 200 []，不能用），直接傳送遇到 401/403 也會立刻重新檢查。

## 一鍵讀全身（F3）

開著裝備欄（I）按一下 F3：儀表板把滑鼠依序移到 10 個裝備格、每格送出遊戲的複製鍵，讀完把滑鼠移回原位，裝備自動放進對應格子（有 PoB2 人物時一併交給 PoB2）。只移動游標＋複製，不點擊、不送伺服器動作；但它是自動化輸入，自行判斷。

- 位置怎麼來：勾「讀到裝備自動放入」後，用一般熱鍵（F2）逐格讀過一次，儀表板就記下每格的螢幕座標（`slot_positions.json`）。換解析度／視窗位置後逐格重讀一次即可，設定裡也能清除。
- 讀到的物品如果不屬於那一格（例如裝備欄沒開或位置變了），不會放進去，會提示重讀。

## 讀取台服角色（poe2db）

按上方「讀取台服角色」：從遊戲的 Client.txt 找出角色名，到 poe2db 的公開角色頁（`poe2db.tw/tw/poe_build?name=角色名`）拿 PoB2 碼匯入，裝備、天賦、寶石一次帶入。

poe2db 的「角色匯入PoB」用台服官方 OAuth 登入取得角色資料。poe2db 還沒有你的角色時，儀表板會開一個 poe2db 視窗：按「登入 台服 帳號」授權一次、點角色，讀到 PoB2 碼後視窗自動關閉。資料時間以 poe2db 頁面上顯示的為準；遊戲裡換了裝備，要在 poe2db 更新角色後再按一次。

「匯入流派」也可以直接貼 poe2db 角色頁連結。

## 自動更新

儀表板約每 10 分鐘 `git fetch` 一次；分支有新版時自動 `git pull --ff-only` 並重開自己（相依套件有變才 `uv sync --extra buyer`），開著的網頁會自己重新載入。設定裡可以關掉，或按「立刻檢查更新」。本機有改過的檔案不會被覆蓋：不能 fast-forward 時只會提示。

## 台服 / 國際服（儀表板與 MCP 共用）

儀表板、`poe2` CLI 與 MCP 讀同一個設定（`%APPDATA%\poe2brain-buyer\settings.json` 的 `server`），程式在 `src/poe2brain/trade/servers.py`：

- 切換：儀表板設定，或 `uv run poe2 trade server tw`（`intl` 切回國際服）；臨時覆寫用環境變數 `POE2BRAIN_TRADE_SERVER`。
- 台服時，交易 API、交易站連結、限速都改走 `pathofexile.tw`。
- 台服聯盟是中文（`標準模式` / `專家模式` / 賽季名）。MCP 傳入的國際服聯盟名會自動對到台服：Standard→標準模式、Hardcore→專家模式，賽季聯盟優先用儀表板設定的聯盟，否則取台服 `/api/trade2/data/leagues` 列出的賽季。
- poe.ninja 參考價是國際服市場，不是台服行情。
