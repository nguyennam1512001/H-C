# H-C daily reports

The combined workflow **Lấy ngân sách + Ads + đơn hàng Nhanh + nối Report** runs every day at 06:00 Asia/Ho_Chi_Minh (23:00 UTC). It fetches the prior Vietnam calendar day for the six Meta ad accounts and Nhanh business 230846.

The budget job reconstructs campaign budget values as of the end of the selected day from Meta campaign data and budget-change activity. It clears old values in `Data gốc tải về!C3:G` and writes account ID, campaign ID, campaign name, status, and budget. Meta activity history is needed to reverse budget changes made after the report date. Dates older than 90 days are rejected.

The Ads job clears `Data gốc tải về!M3:U` and writes campaign rows. It fetches campaign-level spend and actions: comments (`comment`), messaging conversations started (`onsite_conversion.messaging_conversation_started_7d`), and purchases (`omni_purchase`). Campaign status is `active` when Meta reports `ACTIVE`; otherwise it is `inactive`.

The Nhanh job fetches orders created on the report date, excludes order sources exactly equal to `Đơn tách` and `Đơn đổi`, and replaces `Data gốc tải về!AD3:AI` with one row per product: product name, sale price, quantity, product discount, sale price × quantity − product discount, and order source.

After the budget, Ads, and Nhanh jobs all succeed, the final job copies values from `Report ADS-Nhanh!AB4:AR` through the last nonempty row and appends them as values to the next available row in columns `AV:BL`. If any upstream job fails, this append job is skipped.

## One-time setup

1. In Meta for Developers, create or use an app with Marketing API access. Create a system-user access token with `ads_read` and access to all six ad accounts. Do not commit or paste the token into the repository.
2. In Google Cloud, enable the Google Sheets API and create a service account key. Share the target spreadsheet with the service account email as an Editor.
3. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret**. Add:
   - `META_ACCESS_TOKEN`: the Meta token.
   - `META_AD_ACCOUNT_IDS`: comma-separated numeric IDs for the six ad accounts.
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: the full JSON contents of the Google service account key.
   - `NHANH_APP_ID`: the Nhanh app ID.
   - `NHANH_ACCESS_TOKEN`: the access token authorized for business `230846`.
4. Open **Actions → Lấy ngân sách + Ads + đơn hàng Nhanh + nối Report → Run workflow** to run the combined workflow manually.

The combined workflow has one optional `report_date` text input in `YYYY-MM-DD` format. Leave it blank to use yesterday in Vietnam time. GitHub Actions does not provide a native date-picker input. Scheduled runs use yesterday in Vietnam time.

## Manual workflows

- **Lấy ngân sách** fetches historical campaign budgets for the chosen date, clears `Data gốc tải về!C3:G`, then writes the five budget columns. It is manual-only; the combined workflow also runs this budget step on schedule.
- **Lấy chi tiêu Ads** can be run manually to replace the Ads data.
- **Lấy đơn hàng Nhanh** can be run manually to replace the Nhanh order data.

For each workflow, leave `report_date` blank to use yesterday or enter a date as `YYYY-MM-DD`. The Nhanh API token must be authorized for the order-list permission. Keep all tokens and service-account keys in GitHub Actions secrets; do not paste them into chat or commit them.

If an API request fails, the corresponding sheet replacement is not sent. The combined workflow does not append Report values unless budget, Ads, and Nhanh steps all succeed.
