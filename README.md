# The Dryden – RSS 2.0 feeds for Pinterest

This repo builds valid RSS 2.0 feeds from your Shopify blog, pages and
metaobjects. It also makes a branded Pin image for every item that has no
photo, and serves everything on your own domain:

    https://thedryden.com/apps/feeds/<feed>.xml

It costs nothing to run. GitHub Actions builds the feeds every 30 minutes,
GitHub Pages hosts the files, and a Shopify app proxy puts them under
thedryden.com.

```
Shopify Admin API ──► GitHub Action (every 30 min) ──► gh-pages branch ──► GitHub Pages
                                                                              ▲
Pinterest ──► https://thedryden.com/apps/feeds/fitness.xml ── Shopify app proxy ┘
```

## Feeds

| Feed | URL |
|---|---|
| All content | https://thedryden.com/apps/feeds/all.xml |
| Blog articles | https://thedryden.com/apps/feeds/blog.xml |
| Fitness | https://thedryden.com/apps/feeds/fitness.xml |
| Calculators | https://thedryden.com/apps/feeds/calculators.xml |
| Online tools | https://thedryden.com/apps/feeds/tools.xml |
| Recipes | https://thedryden.com/apps/feeds/recipes.xml |
| Nutrition | https://thedryden.com/apps/feeds/nutrition.xml |
| Workouts | https://thedryden.com/apps/feeds/workouts.xml |
| Running | https://thedryden.com/apps/feeds/running.xml |
| Personal finance | https://thedryden.com/apps/feeds/personal-finance.xml |
| Unit conversions | https://thedryden.com/apps/feeds/unit-conversions.xml |
| Free printables | https://thedryden.com/apps/feeds/printables.xml |

Also available: `https://thedryden.com/apps/feeds/stats.json`, which lists
item counts, exclusions and image sources, and `validation.json`, which holds
the results of the last check.

## One-time setup (about 20 minutes)

### 1. GitHub repo and Pages
1. Create a free GitHub account if you don't have one. Create a **public**
   repo called `dryden-feeds` and upload everything in this folder to it.
   (The fonts need to be in `generator/fonts/`.)
2. Go to **Settings → Pages**. Set Source to "Deploy from a branch", choose
   Branch `gh-pages` and folder `/ (root)`. The branch appears after the first
   run in step 4, so come back to this step then.
3. Go to **Settings → Actions → General**. Under "Workflow permissions",
   choose **Read and write**.

### 2. Shopify app (free, in the Dev Dashboard)
1. Open https://dev.shopify.com/dashboard and choose **Create app**, then
   **Start from Dev Dashboard**. Name it `Dryden RSS Feeds`.
2. Create a **version** with these settings:
   - Access scopes: `read_content, read_files, read_metaobjects, read_online_store_pages, write_app_proxy` (the App proxy section only appears after `write_app_proxy` is added)
   - **App proxy**: Prefix `apps`, Subpath `feeds`, Proxy URL
     `https://edemm000.github.io/dryden-feeds`
   - App URL: the same GitHub Pages URL
3. Release the version, then **Install** the app on *The Dryden*
   (littlebylittle01.myshopify.com).
4. Copy the app's **Client ID** and **Client secret** from its Settings page.

### 3. Secrets
In the GitHub repo, go to **Settings → Secrets and variables → Actions** and
add two secrets:
- `SHOPIFY_CLIENT_ID`
- `SHOPIFY_CLIENT_SECRET`

The Action swaps them for a short-lived Admin API token on each run (the
client credentials grant). No token is ever saved.

### 4. First run
Go to **Actions → Build RSS feeds → Run workflow**. After it finishes (about
2 minutes), turn on Pages as described in step 1.2. Then open
https://thedryden.com/apps/feeds/all.xml.

### 5. Pinterest
Pinterest only accepts feeds from a claimed website, so make sure
thedryden.com is claimed first. Then go to **Settings → Create Pins in bulk →
Auto-publish → Connect RSS feed** (on a desktop computer). Add each feed and
pick a board for it.

Connect **either** `all.xml` **or** the topic feeds, not both. One item can be
in several topic feeds (a running calculator is in Running and Calculators).
If you connect overlapping feeds, Pinterest will pin that item once per board.
Pick the topic feeds that match your boards.

## How it decides what goes in a feed

**Included:** published blog articles, published pages, and active
metaobjects (recipes, smoothies, exercises, workouts, yoga, Pilates and
activities) that have a web page.

**Left out automatically:**
- drafts, unpublished and future-dated items
- anything hidden from search engines (`seo.hidden`)
- articles whose `dryden.canonical` points to another URL (duplicates)
- items with the same title or URL as an earlier item (the earliest is kept,
  so its GUID never changes)
- policy, contact, search and hub pages (list in `feeds_config.json`)
- anything with no title or with a link outside thedryden.com
- photos that don't load (checked once, then cached) or are under 600 px wide.
  These items get a generated Pin instead.

**Leaving out one item by hand:** open the article or page in Shopify admin
and tick **Leave out of RSS feeds** under Metafields. On articles, adding the
tag `rss-exclude` also works.

**Topics** are matched by tags, titles, page templates and metaobject types.
The rules are in `generator/feeds_config.json`, which you can edit.

## Images

The generator picks each item's image in this order:
1. **Pin image** metafield (Shopify admin → article/page → Metafields → Pin image).
   Use this for a hand-made 1000×1500 Pin.
2. The article's featured image, or the first image in the content.
3. For metaobjects, the `photo` field.
4. Otherwise, an **automatic branded Pin** (1000×1500 JPEG). It shows the
   title, a topic label, a key number when the title has one (for example
   "354 kcal"), a topic graphic and a call to action. Each topic has its own
   colours. These are served from `https://thedryden.com/apps/feeds/pins/`.

## No duplicate Pins

Each item has a GUID built from its Shopify ID, for example
`thedryden-article-564801273891`. Pinterest uses the GUID to recognise items
it has already pinned. The GUID stays the same when you change the item's
title, handle or image, and the same item has the same GUID in every feed.

## Caching and load
- The Action runs every 30 minutes (about 30 Admin API calls, well under
  Shopify's limits). It publishes only when a feed or Pin has changed.
- Image checks are cached between runs, so each image is checked once.
- GitHub Pages serves the files from its CDN, so your Shopify store does no
  work when Pinterest or a reader fetches a feed.

## Number of items
- Default: every eligible item (`defaults.limit` is 0, meaning no limit, in
  `feeds_config.json`).
- Per feed: add `"limit": 100` to that feed's entry.
- One-off: Actions → Run workflow → enter a number.

Pinterest makes at most 200 Pins a day and publishes the oldest items first.

## Optional: rebuild as soon as you publish
Send a `repository_dispatch` event with type `content-published`, for example
from Shopify Flow's "Send HTTP request" action. Use a GitHub fine-grained
token that has the "Contents: read/write" permission:

    POST https://api.github.com/repos/edemm000/dryden-feeds/dispatches
    {"event_type": "content-published"}

## Running it locally

    pip install pillow
    SHOPIFY_CLIENT_ID=... SHOPIFY_CLIENT_SECRET=... python generator/build_feeds.py --out public
    python generator/validate_feeds.py public

The Inter font files in `generator/fonts` are under the SIL Open Font License
(see `LICENSE-Inter.txt`).
