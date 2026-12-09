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
