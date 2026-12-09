# 劇情路線資料（PoE2 campaign route）

`guide.json` 取自 [exile-appraiser（流亡鑑價）](https://github.com/Hsiung-Shao/exile-appraiser)
的 `data/poe2/campaign/guide.json`，作者 Hsiung-Shao，MIT 授權（全文見 `LICENSE.exile-appraiser`）。
路線文字來自該專案整理的繁中攻略；區域名與章名取自 GGPK。本專案只負責顯示與進度追蹤，未修改資料內容。

來源版本記在 `SOURCE.json`。更新：

```
uv run python scripts/sync_campaign_route.py            # 拉 exile-appraiser 最新 main
uv run python scripts/sync_campaign_route.py --ref v0.6.3
```

腳本會印出步驟數的差異；看過再 commit。

儀表板本身也能更新路線（不用等新版程式）：劇情路線區塊的「檢查路線更新」，或開服後每 3 小時自動檢查。
有新版時只會顯示差異（各章步驟數、新區域），按「套用新路線」才會換；下載的檔案放在
`%APPDATA%\poe2brain-buyer\campaign_data\`，進度照區域接上。資料格式不對或授權不是 MIT 就不套用。

路線資料裡沒有的劇情區域（例如 1.0 新增的第 5、6 章）會顯示「資料待確認」，不給方向；
進過的區域 id、等級、遊戲裡的中文區名記在 campaign.json 的 `unknown`，之後拿來校正路線。

`layout_tips.json` 的 `_game_version` 記這份方向提示是哪個版本整理的；1.0 上線後舊版會標「可能已變」。
