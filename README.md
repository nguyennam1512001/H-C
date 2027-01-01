# H-C daily Meta Ads report

This workflow runs every day at 06:00 Asia/Ho_Chi_Minh (23:00 UTC). It fetches the previous calendar day for the ad accounts supplied by the `META_AD_ACCOUNT_IDS` secret, then clears `Data gốc tải về!M3:U` and writes campaign rows to columns N:U. Columns V:X are not changed.

The source metrics are campaign-level spend and actions: comments (`comment`), messaging conversations started (`onsite_conversion.messaging_conversation_started_7d`), and purchases (`omni_purchase`). Campaign status is written as `active` when Meta reports `ACTIVE`; every other effective status is written as `inactive`.

## One-time setup

1. In Meta for Developers, create or use an app with Marketing API access. Create a system-user access token with `ads_read` and access to all six ad accounts. Do not commit or paste the token into the repository.
2. In Google Cloud, enable the Google Sheets API and create a service account key. Share the target spreadsheet with the service account email as an Editor.
3. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret**. Add:
   - `META_ACCESS_TOKEN`: the Meta token.
   - `META_AD_ACCOUNT_IDS`: comma-separated numeric IDs for the ad accounts to include.
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: the full JSON contents of the Google service account key.
4. Open the report workflow under **Actions** and run **Run workflow** once to confirm the credentials and permissions. Subsequent scheduled runs start daily at 06:00 Vietnam time.

The scheduled run computes yesterday in Vietnam time. Manual runs show an optional `report_date` text field in the GitHub **Run workflow** form; enter `YYYY-MM-DD`, or leave it blank to use yesterday. GitHub Actions does not provide a native calendar-picker input. Future dates and invalid date formats are rejected. Before fetching daily data, each ad account's UTC offset at the start and end of the selected date is compared with Vietnam time. Different timezone names are accepted when both day boundaries align. It retrieves all Meta data before changing the Sheet and uses one bounded Google Sheets batch update for the replacement. If an API request fails, an account's day boundaries do not align with Vietnam time, or the batch is rejected, the previous values remain in place. A successful run with no campaign rows clears M3:U and leaves it empty.
