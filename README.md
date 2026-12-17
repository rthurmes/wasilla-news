# Mat-Su News

A personal page that collects Wasilla and Mat-Su Valley news without Facebook.
It rebuilds every hour on GitHub Actions and is published with GitHub Pages at
https://rthurmes.github.io/wasilla-news/.

## Sources

| Source | How |
|---|---|
| Mat-Su Sentinel (now includes the Frontiersman) | RSS |
| KTNA | RSS |
| Anchorage Daily News | RSS, kept only if it mentions a Mat-Su place |
| KTUU / Alaska's News Source | RSS, kept only if it mentions a Mat-Su place |
| City of Wasilla news, alerts, and calendar | RSS |
| Alaska State Troopers daily dispatch | Reads the last 7 daily pages, keeps Mat-Su locations |
| Mat-Su Borough press releases | Reads matsugov.us/news |
| National Weather Service alerts for Wasilla | API, no key |
| Alaska 511 road events within 80 km of Wasilla | API, optional free key |

To add or remove a feed, edit `FEEDS` near the top of `build.py`.
Place names used for filtering are in `MATSU_TERMS` and `TROOPER_PLACES`.

## Run it locally

    pip install -r requirements.txt
    python build.py
    open site/index.html

## Optional: road alerts from Alaska 511

1. Make a free account at https://511.alaska.gov/my511/register.
2. Request a developer key from https://511.alaska.gov/developers/doc.
3. In the GitHub repo, go to Settings → Secrets and variables → Actions and
   add a secret named `ALASKA511_KEY`.


The build tells search engines not to index the page. If you later buy a domain,
add it as an Actions variable named `SITE_DOMAIN` and set it under Settings → Pages.
