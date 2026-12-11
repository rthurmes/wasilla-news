# Mat-Su News

A personal page that collects Wasilla and Mat-Su Valley news without Facebook.
It rebuilds every hour on GitHub Actions and is published with GitHub Pages at
beanseverywhere.com.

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

## Hooking up beanseverywhere.com

1. Buy the domain at any registrar (Cloudflare, Porkbun, or Namecheap all work).
2. In the registrar's DNS settings, add these records:

   | Type | Name | Value |
   |---|---|---|
   | A | @ | 185.199.108.153 |
   | A | @ | 185.199.109.153 |
   | A | @ | 185.199.110.153 |
   | A | @ | 185.199.111.153 |
   | AAAA | @ | 2606:50c0:8000::153 |
   | AAAA | @ | 2606:50c0:8001::153 |
   | AAAA | @ | 2606:50c0:8002::153 |
   | AAAA | @ | 2606:50c0:8003::153 |
   | CNAME | www | rthurmes.github.io |

   Delete any "parking" A or CNAME records the registrar added for `@` or `www`.
   On Cloudflare, set these records to "DNS only" (grey cloud).
3. In the GitHub repo: Settings → Pages → Source: **GitHub Actions**. Under
   Custom domain enter `beanseverywhere.com`, save, and tick **Enforce HTTPS**
   once it's offered (can take up to an hour after DNS changes).

The build also writes a `CNAME` file and tells search engines not to index the page.
