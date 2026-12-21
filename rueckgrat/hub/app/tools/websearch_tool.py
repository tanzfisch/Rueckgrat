from typing import Dict, Any, Optional
from zoneinfo import ZoneInfo
import re
import json
from .tool import Tool
from . import prompts
from app.tasks.find_answer_task import FindAnswerTask
from app.utils.clock import user_timezone
from app.utils.user_location import UserLocation
import time
from contextvars import copy_context
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeoutError
import tldextract
from bs4 import BeautifulSoup
from ddgs import DDGS
from app.utils.content_filter import strip_text_noise
from app.utils.page_render import render_page
from app.utils.url_check import is_public_http_url, fetch, FetchBlocked
from app.utils.library import Library, LibraryError
from app.utils.wikipedia import (
    WikipediaError, WikipediaUnreachable, is_wikipedia_book, library_page_summary,
    library_summary, wikipedia_hit, wikipedia_page_summary,
)

from app.common import get_logger, MessageQueue
logger = get_logger()

class WebsearchTool(Tool):
    db = None   # wired by ToolRegistry so prompt_for can look up the user's websearch location (#265)
    description = prompts.WEBSEARCH_DESCRIPTION
    requires_any = ("internet", "library")     # the web and the offline library (Project NOMAD). its subclasses set their own
    GOOD_ANSWERS = 3            # answers in the result, the web's and the library's compete for them by quality
    LIBRARY_PAGES = 6           # offline: the best library hits read per search
    LIBRARY_PAGES_ONLINE = 3    # next to the web: fewer, their answer finding shares the llm with the web pages'
    LIBRARY_PAGE_CHARS = 8000   # of one library page's text, for the answer finding
    # #256 tune tries (dataset of 460 rows, the classifier's table): 0. baseline: fp 0+76 (+24 overruled) weak 29 miss 11 ok 9/49
    # 1. judge mandatory "who, what, when, where, why or how, or to explain it, however well known or well established": fp 0+72 weak 28 miss 12 ok 9/49 (reverted)
    # 2. judge "the reply must quote a source, so a well-known fact still needs this TOOL": fp 0+69 weak 26 miss 15 ok 8/49 (worse, reverted)
    # 3. question_llm "also facts everyone knows and textbook science, why and explain": fp 0+76 (+26 overruled) weak 28 miss 10 ok 11/49 (kept)
    # 4. 3 plus judge "even when you already know the answer or it is a well-known fact": fp 0+79 weak 28 miss 12 ok 9/49 (reverted)
    # 5. 3 plus judge recommended "explanations, how-tos, recommendations, products, prices or deals": fp 0+84 (+25 overruled) weak 28 miss 10 ok 11/49 (no gain, more fp, reverted)
    # the classifier keeps saying "well known, no search needed" for who-wrote and capital-of rows whatever the wording
    thresholds = (0.2, 1.0)    # (recommended, mandatory)
    detection = "llm"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    question_llm = [
        "The TEXT asks about facts or asks to explain something real, also facts everyone knows and textbook science: "
        "who, what, when, where, why or how about people, places, events, history, science, products, prices, deals or news. "
        "No for weather forecasts, the time, currency conversion, maths, opinions, small talk, and writing or rewriting text."
    ]
    classify_judge = (     # #256 not "needs": the classifier said no to every fact it already knew
        "Judge whether the TEXT asks a factual question this TOOL looks up online, even when you already know the answer:\n"
        "- mandatory: it asks who, what, when, where or how about something real: people, places, events, history, science or news\n"
        "- recommended: facts from the web could help the reply, for example about products, prices or deals\n"
        "- none: weather forecasts, the time, currency conversion, maths, opinions, small talk, or writing or rewriting text")

    @classmethod
    def name(cls) -> str: 
        return "websearch"

    def _timezone(self) -> Optional[ZoneInfo]:
        """the user's timezone for the answer finding (FindAnswerTask, FindOfferTask), None without a user or db"""
        return user_timezone(self.db, self.get_user_id()) if self.db is not None and self.get_user_id() is not None else None

    def _online(self) -> bool:
        return self.infrastructure is None or self.infrastructure.available("internet")

    def _library(self) -> Optional[Library]:
        nomad = self.infrastructure.nomad() if self.infrastructure is not None else None
        return nomad.library() if nomad is not None else None
    
    def _keep_content_lines(self, text):
        # sentences, headlines and live blog posts have 4+ words, times, scores and prices have digits. menu items have neither
        return '\n'.join(line for line in text.splitlines() if len(line.split()) >= 4 or re.search(r'\d', line))

    @staticmethod
    def _site(url: str) -> str:
        """the registered domain of url: https://www.priceme.co.nz/... is priceme.co.nz"""
        ext = tldextract.extract(url)
        return f"{ext.domain}.{ext.suffix}"

    def _get_org_name(self, url: str) -> str:
        domain = self._site(url)
        org_map = {
            "google.com": "Google",
            "microsoft.com": "Microsoft",
            "apple.com": "Apple",
            "github.com": "GitHub",
            "amazon.com": "Amazon",
            "facebook.com": "Meta",
            "meta.com": "Meta",
            "twitter.com": "X",
            "x.com": "X",
            "instagram.com": "Meta",
            "linkedin.com": "LinkedIn",
            "oracle.com": "Oracle",
            "ibm.com": "IBM",
            "intel.com": "Intel",
            "amd.com": "AMD",
            "nvidia.com": "NVIDIA",
            "adobe.com": "Adobe",
            "salesforce.com": "Salesforce",
            "sap.com": "SAP",
            "cisco.com": "Cisco",
            "walmart.com": "Walmart",
            "exxonmobil.com": "ExxonMobil",
            "gm.com": "General Motors",
            "ford.com": "Ford",
            "unitedhealth.com": "UnitedHealth Group",
            "cvshealth.com": "CVS Health",
            "berkshirehathaway.com": "Berkshire Hathaway",
            "alphabet.com": "Alphabet",
            "mckesson.com": "McKesson",
            "chevron.com": "Chevron",
            "costco.com": "Costco",
            "jpmorganchase.com": "JPMorgan Chase",
            "home depot.com": "Home Depot",  # Note: adjust key if needed
            "walgreensbootsalliance.com": "Walgreens",
            "target.com": "Target",
            "tesla.com": "Tesla",
            "bankofamerica.com": "Bank of America",
            "wellsfargo.com": "Wells Fargo",
            "verizon.com": "Verizon",
            "atandt.com": "AT&T",
            "comcast.com": "Comcast",
            "pepsico.com": "PepsiCo",
            "pfizer.com": "Pfizer",
            "abbott.com": "Abbott",
            "johnsonandjohnson.com": "Johnson & Johnson",
            "procterandgamble.com": "Procter & Gamble",
            "cocacola.com": "Coca-Cola",
            "nytimes.com": "New York Times",
            "cnn.com": "CNN",
            "bbc.com": "BBC",
            "foxnews.com": "Fox News",
            "reuters.com": "Reuters",
            "apnews.com": "AP News",
            "theguardian.com": "The Guardian",
            "washingtonpost.com": "Washington Post",
            "wsj.com": "Wall Street Journal",
            "bloomberg.com": "Bloomberg",
            "news.ycombinator.com": "Hacker News",
            "dev.to": "DEV Community",
            "stackoverflow.com": "Stack Overflow",
            "github.com": "GitHub",
            "techcrunch.com": "TechCrunch",
            "arstechnica.com": "Ars Technica",
            "dzone.com": "DZone",
            "slashdot.org": "Slashdot",
            "infoq.com": "InfoQ",
            "medium.com": "Medium",
            "gamedeveloper.com": "Game Developer",
            "gamefromscratch.com": "GameFromScratch",
            "gamedev.net": "GameDev.net",
            "gamesindustry.biz": "GamesIndustry.biz",
            "kotaku.com": "Kotaku",
            "polygon.com": "Polygon",
            "ign.com": "IGN",
            "unity.com": "Unity",
            "unrealengine.com": "Unreal Engine",
            "yahoo.com": "Yahoo News",
            "msn.com": "MSN",
            "forbes.com": "Forbes",
            "usatoday.com": "USA Today",
            "espn.com": "ESPN",
            "nbcnews.com": "NBC News",
            "aljazeera.com": "Al Jazeera",
            "theatlantic.com": "The Atlantic",
            "daily.dev": "daily.dev",
            "freecodecamp.org": "freeCodeCamp",
            "sdtimes.com": "SD Times",
            "hackernews.com": "Hacker News",  # alias
            "reddit.com": "Reddit",
            "engineering.fb.com": "Meta Engineering",
            "netflixtechblog.com": "Netflix Tech Blog",
            "gameinformer.com": "Game Informer",
            "newzoo.com": "Newzoo",
            "appdevelopermagazine.com": "App Developer Magazine",
            "weather.com": "The Weather Channel",
            "accuweather.com": "AccuWeather",
            "wunderground.com": "Weather Underground",
            "weather.gov": "National Weather Service",
            "noaa.gov": "NOAA",
            "metoffice.gov.uk": "UK Met Office",
            "yr.no": "YR",
            "metservice.com": "MetService",
            "weatherwatch.co.nz": "WeatherWatch",
            "weather.niwa.co.nz": "NIWA Weather",
            "metvuw.com": "MetVUW",
            "stuff.co.nz": "Stuff",
            "nzherald.co.nz": "NZ Herald",
            "rnz.co.nz": "RNZ",
            "1news.co.nz": "1News",
            "tvnz.co.nz": "TVNZ",
            "newsroom.co.nz": "Newsroom",
            "thespinoff.co.nz": "The Spinoff",
            "spiegel.de": "Der Spiegel",
            "zeit.de": "Die Zeit",
            "faz.net": "FAZ",
            "sueddeutsche.de": "Süddeutsche Zeitung",
            "bild.de": "Bild",
            "tagesschau.de": "Tagesschau",
            "dw.com": "Deutsche Welle",
            "rt.com": "Russia Today",
            "apolut.net": "Apolut",
            "nachdenkseiten.de": "NachDenkSeiten"
        }

        return org_map.get(domain, domain)

    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    PAGE_TIMEOUT = 8            # seconds per page, the pages of a batch load in parallel
    BROWSER_FALLBACK = False    # websearch falls back to the search snippet, it can't wait for a browser per result
    MIN_PAGE_CHARS = 200        # less text than this is not worth reading
    THIN_PAGE_CHARS = 500       # less than this from plain http looks like a javascript page, try the browser
    BLOCKED_STATUS = {401, 403, 429, 503}   # bot walls, a real browser often gets through
    OVERLAY = re.compile(r"cookie|consent|gdpr|paywall|banner|modal|popup|overlay", re.IGNORECASE)
    OVERLAY_MAX_WORDS = 80      # only short overlays go, a "hero-banner" holding the lead paragraph stays
    CHALLENGE = re.compile(r"not a (ro)?bot|checking your browser|just a moment|enable javascript and cookies|"
                           r"verify you are human|access denied", re.IGNORECASE)   # bot wall pages, not content

    def _is_overlay(self, elem) -> bool:
        attrs = " ".join(elem.get("class") or []) + " " + (elem.get("id") or "")
        return bool(self.OVERLAY.search(attrs)) and len(elem.get_text(" ", strip=True).split()) < self.OVERLAY_MAX_WORDS

    @staticmethod
    def _json_ld_nodes(soup) -> list:
        """every json object in the page's json-ld scripts, outer ones before the ones inside them"""
        nodes = []
        def walk(node):
            if isinstance(node, dict):
                nodes.append(node)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        for script in soup.find_all("script", type="application/ld+json"):
            try:
                walk(json.loads(script.string or ""))
            except ValueError:
                continue
        return nodes

    def _structured_text(self, soup) -> str:
        """text a page carries for search engines: json-ld articleBody (also of live blog updates), else og:description"""
        bodies = [node["articleBody"].strip() for node in self._json_ld_nodes(soup) if isinstance(node.get("articleBody"), str)]
        if bodies:
            return "\n".join(bodies)
        meta = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
        return (meta.get("content") or "").strip() if meta else ""

    def _parse_html(self, html, url) -> Dict[str, Any]:
        """text, images and url of one page. html as bytes lets bs4 find the charset (meta tag or detection)
        instead of requests' latin-1 guess when the server sends none"""
        soup = BeautifulSoup(html, 'html.parser')
        structured = self._structured_text(soup)
        extras = self._page_extras(soup, url)

        for tag in soup(["script", "style", "noscript", "iframe", "nav", "header", "footer", "aside", "form", "button", "svg"]):
            tag.decompose()
        # collect first, decompose after: decomposing while find_all walks the tree would visit dead children
        overlays = [elem for elem in soup.find_all(['div', 'section']) if self._is_overlay(elem)]
        for elem in overlays:
            if not elem.decomposed:
                elem.decompose()

        text = self._keep_content_lines(strip_text_noise(soup.get_text(separator='\n', strip=True)))
        if len(structured) > len(text):
            text = structured

        images = [img.get('src') or img.get('data-src') or img.get('data-original')
                for img in soup.find_all('img') if img.get('src') or img.get('data-src')]
        return {"text": text, "images": images, "url": url, **extras}

    def _page_extras(self, soup, url) -> Dict[str, Any]:
        """more of a page for a subclass, read before scripts and overlays are removed (PriceFinderTool: the product)"""
        return {}

    def _readable(self, page: Dict[str, Any]) -> bool:
        """whether a page has enough to read, else the search snippet is used"""
        return len(page["text"]) >= self.MIN_PAGE_CHARS

    def _http_get(self, url):
        # pinned to the checked address, redirects checked hop by hop (url_check). raises FetchBlocked
        resp = fetch(url, headers=self.HEADERS, timeout=self.PAGE_TIMEOUT)

        # Handle JS/meta redirect pages
        if len(resp.text.strip()) < 500 and ('location.replace' in resp.text or 'http-equiv="refresh"' in resp.text):
            match = re.search(r'location\.replace\("([^"]+)"\)', resp.text) or \
                    re.search(r'URL=([^"]+)', resp.text)
            if match:
                redirect_url = match.group(1)
                if not redirect_url.startswith('http'):
                    redirect_url = 'https://' + redirect_url.lstrip('/')
                logger.debug(f"following redirect to {redirect_url}")
                resp = fetch(redirect_url, headers=self.HEADERS, timeout=self.PAGE_TIMEOUT)
        return resp

    def _extract_page(self, url) -> Optional[Dict[str, Any]]:
        """reads one page: plain http first, the headless browser (if BROWSER_FALLBACK) when that is blocked
        or comes back too thin. returns {"text", "images", "url"} or None"""
        logger.info(f"extract from page {url}")
        page, try_browser = None, False
        try:
            resp = self._http_get(url)
            if resp.status_code in self.BLOCKED_STATUS:
                logger.debug(f"{url} answered {resp.status_code}")
                try_browser = True
            else:
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "").lower()
                if content_type and "html" not in content_type and "xml" not in content_type:
                    logger.debug(f"not reading {url}, it is {content_type}")
                    return None
                page = self._parse_html(resp.content, resp.url)
                try_browser = len(page["text"]) < self.THIN_PAGE_CHARS
        except FetchBlocked:
            # logged at debug by url_check
            return None
        except Exception as e:
            logger.error(f"failed to extract {url}: {repr(e)}")

        if try_browser and self.BROWSER_FALLBACK:
            rendered = render_page(url, self.HEADERS["User-Agent"])
            if rendered and is_public_http_url(rendered[0]):
                rendered_page = self._parse_html(rendered[1], rendered[0])
                logger.debug(f"browser got {len(rendered_page['text'])} characters from {url}")
                if not page or len(rendered_page["text"]) > len(page["text"]):
                    page = rendered_page

        if not page or not self._readable(page):
            logger.debug(f"was not able to get text from {url}")    # usual, the snippet is used then
            return None
        if len(page["text"]) < self.THIN_PAGE_CHARS * 2 and self.CHALLENGE.search(page["text"]):
            logger.warning(f"{url} is behind a bot wall")
            return None
        return page

    # all ddgs 9.16.0 text engines, best first (results of higher engines come first). every engine runs in its
    # own thread with its own try/except: ddgs' own multi-backend search drops good results when another engine
    # fails first (ddgs issue #427)
    # (backend, attempts)   status measured from this network on 2026-10-17, yandex and bing on 2026-11-02 (ddgs 9.16.0 and 9.16.1)
    SEARCH_BACKENDS = [
        ("yandex", 1),      # 7-10 results in 5 of 5 calls
        ("bing", 1),        # 7 results in 4 of 5 calls
        ("yahoo", 3),       # works, ~7 results, but empty in ~40% of calls -> retries
        ("duckduckgo", 1),  # mostly blocked (HTTP 202 bot challenge), 10 results when it gets through
        ("wikipedia", 1),   # 1 article, only for single-topic queries
        ("grokipedia", 1),  # 1 article, only for single-topic queries
        ("startpage", 1),   # HTTP 200 but no results
        ("mojeek", 1),      # HTTP 200 but no results
        ("brave", 1),       # blocked (HTTP 429)
        ("google", 1),      # blocked (HTTP 403)
    ]
    SEARCH_DEADLINE = 20  # seconds for the whole search, all engines and retries together

    def _search_engine(self, backend, attempts, query, max_results, deadline):
        """runs in a worker thread, returns the engine's hits or [] (never raises)"""
        for attempt in range(1, attempts + 1):
            remaining = deadline - time.monotonic()
            if remaining < 1:
                break
            try:
                return DDGS(timeout=min(10, int(remaining))).text(query, max_results=max_results, backend=backend)
            except Exception as e:
                logger.debug(f"websearch {backend} attempt {attempt}/{attempts} failed {repr(e)}")   # usual, some engine always fails
                if attempt < attempts:
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
        return []

    def _web_search(self, query, num_results):
        logger.debug(f"search query: {query}")
        deadline = time.monotonic() + self.SEARCH_DEADLINE
        hits_by_backend = {}

        def merged():
            # dedupe by url, results of higher ranked engines first
            results, seen, contributed = [], set(), []
            for backend, _ in self.SEARCH_BACKENDS:
                added = 0
                for hit in hits_by_backend.get(backend, []):
                    # "+" opening the path is a duckduckgo artifact (rbnz.govt.nz/+statistics next to /statistics), a "+"
                    # deeper in the path is real (launchpad.net/ubuntu/+source). ads (bing.com/aclick) are no results
                    url = re.sub(r"^(https?://[^/]+/)\+", r"\1", hit.get("href") or "")
                    if url and url not in seen and "bing.com/aclick" not in url and len(results) < num_results:
                        seen.add(url)
                        results.append({
                            'title': hit.get("title", ""),
                            'url': url,
                            'snippet': hit.get("body", "")
                        })
                        added += 1
                if added:
                    contributed.append(f"{backend}:{added}")
            return results, contributed

        executor = ThreadPoolExecutor(max_workers=len(self.SEARCH_BACKENDS), thread_name_prefix="websearch")
        futures = {
            executor.submit(self._search_engine, backend, attempts, query, num_results * 2, deadline): backend  # extra buffer
            for backend, attempts in self.SEARCH_BACKENDS
        }
        try:
            for future in as_completed(futures, timeout=max(0, deadline - time.monotonic())):
                try:
                    hits_by_backend[futures[future]] = future.result()
                except Exception as e:
                    logger.warning(f"websearch {futures[future]} failed {repr(e)}")
                if len(merged()[0]) >= num_results:
                    break
        except FuturesTimeoutError:
            logger.warning(f"websearch deadline of {self.SEARCH_DEADLINE}s reached")
        finally:
            # don't wait for stragglers, their ddgs timeout ends them in the background
            executor.shutdown(wait=False, cancel_futures=True)

        results, contributed = merged()
        if results:
            logger.debug(f"websearch got {len(results)} results from {', '.join(contributed)}")
        else:
            logger.error(f"failed websearch, no engine gave results for {query}")
        return results

    # dropped from a query for the shorter retry: filler that makes engines find nothing
    FILLER_WORDS = {"a", "an", "the", "how", "to", "for", "of", "in", "on", "and", "or", "with", "what", "which", "is",
                    "are", "best", "practices", "practice", "guide", "tutorial", "tips", "example", "examples", "using", "about"}
    SHORT_QUERY_WORDS = 4

    @classmethod
    def shorter(cls, query: str) -> Optional[str]:
        """the query's first key words without filler (SHORT_QUERY_WORDS), None when that is not shorter"""
        words = [word for word in query.split() if word.lower().strip("?,.!:;\"'") not in cls.FILLER_WORDS]
        short = " ".join(words[:cls.SHORT_QUERY_WORDS])
        return short if short and short != query.strip() else None

    def _wikipedia_answer(self, title: str, lang: str, url: str = "") -> Optional[dict]:
        """the clean article summary as an answer, from the web or the offline library when the web does not answer"""
        article = None
        if self._online():
            try:
                article = wikipedia_page_summary(title, lang)
            except WikipediaUnreachable:
                if self._library() is None:
                    return None
                logger.info(f"wikipedia {title!r}: unreachable, asking the offline library")
            except WikipediaError as e:
                logger.debug(f"wikipedia summary {title!r}: {e}")
                return None
        if article is None:
            library = self._library()
            if library is None:
                return None
            try:
                article = library_summary(library, title, lang)
            except WikipediaError as e:
                logger.debug(f"library wikipedia {title!r}: {e}")
                return None
        return {
            "answer": article["summary"],
            "answer_quality": 9,
            "source": f"{article['book']} (offline library)" if article.get("book") else "Wikipedia",
            "title": article["title"],
            "url": article.get("url") or url,
            "from_wikipedia": True,
        }

    def _first_wikipedia_answer(self, urls: list) -> Optional[dict]:
        """the clean summary of the first top hit that is a Wikipedia article, or None"""
        for url in urls:
            hit = wikipedia_hit(url)
            if hit is not None:
                lang, title = hit
                answer = self._wikipedia_answer(title, lang, url)
                if answer is not None:
                    return answer
        return None

    def _answers(self, query: str, search_query: str) -> list:
        """the good answers to query from the pages a search for search_query finds, [] when there are none"""
        search_results = self._web_search(search_query, 10)
        wiki = self._first_wikipedia_answer([r["url"] for r in search_results])
        wiki_title = wikipedia_hit(wiki["url"])[1].lower() if wiki and wikipedia_hit(wiki["url"]) else None
        good_results = [wiki] if wiki else []
        seen_urls = {wiki["url"]} if wiki else set()
        i = 0
        target = self.GOOD_ANSWERS

        while i < len(search_results) and len(good_results) < target:
            batch = search_results[i:i+5]
            i += len(batch)

            # the pages of a batch load in parallel, a slow site only costs its own timeout
            with ThreadPoolExecutor(max_workers=len(batch), thread_name_prefix="extract") as pool:
                extractions = list(pool.map(self._extract_page, [result["url"] for result in batch]))

            candidates = []
            for result, extraction in zip(batch, extractions):
                if extraction:
                    result["url"] = extraction["url"]
                    information = extraction["text"]
                elif result["snippet"]:
                    # page not readable (javascript, paywall, bot wall), the engine's snippet often has the answer
                    information = f"{result['title']}\n{result['snippet']}"
                else:
                    continue

                if result["url"] in seen_urls:
                    continue
                hit = wikipedia_hit(result["url"])
                if wiki_title and hit is not None and hit[1].lower() == wiki_title:
                    seen_urls.add(result["url"])
                    continue
                seen_urls.add(result["url"])
                candidates.append({"url": result["url"], "title": result["title"], "source": self._get_org_name(result["url"]),
                                   "information": information})
            good_results += self._good_answers(query, candidates, target - len(good_results))
        return good_results

    def _good_answers(self, query: str, candidates: list, target: int) -> list:
        """the answers to query the candidates ({"url", "title", "source", "information"}) give above the quality threshold,
        at most target"""
        threshold = 5
        jobs = []
        for candidate in candidates:
            find_answers_task = FindAnswerTask(question=query, information=candidate["information"], infrastructure=self.infrastructure,
                                             timezone=self._timezone())
            self.add_sub_task(find_answers_task)
            jobs.append((candidate, find_answers_task))
        if jobs:
            self.wait_for([j[1] for j in jobs])

        good_results = []
        for candidate, find_answers_task in jobs:
            url = candidate["url"]
            answer = find_answers_task.get_result()
            if not answer:
                logger.debug(f"no answer for {url}")
                continue
            if answer["quality"] > threshold:
                good_results.append({
                    "answer": answer['answer'],
                    "answer_quality": answer['quality'],
                    "source": candidate["source"],
                    "title": candidate["title"],
                    "url": url,
                })
                if len(good_results) >= target:
                    break
            else:
                logger.debug(f"missed threshold: {answer['answer']} at {answer['quality']}")
        return good_results

    def _library_answers(self, query: str, library: Library, pages: int) -> list:
        """the good answers to query from the offline library. nothing useful (no hits, or no page answers it): once more
        with the key words only, as the web search does. [] when the library search fails"""
        answers = self._library_answers_for(query, query, library, pages)
        short = self.shorter(query)
        if not answers and short:
            logger.info(f"library search found nothing useful for {query!r}, trying {short!r}")
            answers = self._library_answers_for(query, short, library, pages)
        return answers

    def _library_answers_for(self, query: str, search_query: str, library: Library, pages: int) -> list:
        """the good answers to query from the offline library: its search over the books of one language for search_query,
        the best pages hits read (one per book and title)"""
        try:
            hits = library.search(search_query, "en", pages * 2)[:pages]
        except LibraryError as e:
            logger.warning(f"library search {search_query!r} failed: {e}")
            return []
        if not hits:
            return []

        def read(hit):
            try:
                html = library.article(hit["book_id"], hit["path"])
            except LibraryError as e:
                logger.debug(f"library page {hit['url']}: {e}")
                return "", None
            text = Library.page_text(html, self.LIBRARY_PAGE_CHARS)
            lead = None
            if is_wikipedia_book(hit["book_id"]):
                try:
                    lead = library_page_summary(library, hit, html=html)
                except WikipediaError:
                    lead = None
            return text, lead

        with ThreadPoolExecutor(max_workers=len(hits), thread_name_prefix="library") as pool:
            fetched = list(pool.map(read, hits))
        wiki = None
        candidates = []
        for hit, (text, lead) in zip(hits, fetched):
            if wiki is None and lead is not None:
                wiki = {
                    "answer": lead["summary"],
                    "answer_quality": 9,
                    "source": f"{lead['book']} (offline library)" if lead.get("book") else "Wikipedia",
                    "title": lead["title"],
                    "url": lead["url"],
                    "from_wikipedia": True,
                }
            if text and not (wiki is not None and hit["url"] == wiki["url"]):
                candidates.append({"url": hit["url"], "title": hit["title"], "source": f"{hit['book']} (offline library)",
                                   "information": f"{hit['title']}\n{text}"})
        return ([wiki] if wiki else []) + self._good_answers(query, candidates, self.GOOD_ANSWERS)

    def _web_answers(self, query: str) -> list:
        """the good answers to query from the web. nothing useful (no hits, or no page answers it): once more with the
        key words only. [] when the web search fails"""
        try:
            answers = self._answers(query, query)
            short = self.shorter(query)
            if not answers and short:
                logger.info(f"websearch found nothing useful for {query!r}, trying {short!r}")
                answers = self._answers(query, short)
            return answers
        except Exception as e:
            logger.error(f"web search {query!r} failed {e!r}")
            return []

    @staticmethod
    def _answers_of(future, query: str) -> list:
        """the library answers of future (None: no library search), [] when the library search failed"""
        if future is None:
            return []
        try:
            return future.result()
        except Exception as e:
            logger.error(f"library search {query!r} failed {e!r}")
            return []

    def _best(self, answers: list) -> list:
        """the GOOD_ANSWERS best answers by quality, each added as a source. a Wikipedia article summary is always kept"""
        wiki = [a for a in answers if a.get("from_wikipedia")]
        wiki_urls = {a["url"] for a in wiki}
        others = [a for a in answers if not a.get("from_wikipedia") and a["url"] not in wiki_urls]
        best = sorted(others, key=lambda a: a["answer_quality"], reverse=True)[:self.GOOD_ANSWERS]
        seen = {a["url"] for a in best}
        for answer in wiki:
            if answer["url"] not in seen:
                best.append(answer)
                seen.add(answer["url"])
        for answer in best:
            self.add_source(answer["url"], answer["title"])
        return best

    def execute(self) -> None:
        try:
            if not "query" in self.tool_call:
                logger.error("invalid websearch")
                return None
            
            query = self.tool_call["query"]
            online, library = self._online(), self._library()
            MessageQueue().send_status_message("searching the web and the offline library" if online and library is not None
                                               else "searching the web" if online else "searching the offline library")
            # the library on a thread of its own (with this call's context: user, session, quiet), the web here: the
            # library's few requests and its answer finding run while the search engines are asked
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library") if library is not None else None
            try:
                pages = self.LIBRARY_PAGES_ONLINE if online else self.LIBRARY_PAGES
                library_future = pool.submit(copy_context().run, self._library_answers, query, library, pages) if pool else None
                answers = self._web_answers(query) if online else []
                answers += self._answers_of(library_future, query)
            finally:
                if pool is not None:
                    pool.shutdown(wait=False)
            good_results = self._best(answers)

            if good_results:
                self.add_result({"tool": self.name(), "text": self._text(query, good_results)})

        except Exception as e:
            logger.error(f"failed to do a websearch {repr(e)}")

    @staticmethod
    def _text(query: str, answers: list) -> str:
        """the result text for the reply: the answers to query, the most accurate first, one "source: answer (url)" line each"""
        lines = [prompts.WEBSEARCH_ANSWER_LINE.format(source=a["source"], answer=a["answer"], url=a["url"])
                 for a in sorted(answers, key=lambda a: a["answer_quality"], reverse=True)]
        return prompts.WEBSEARCH_FOUND_PART.format(query=query, answers="\n".join(lines))

    @classmethod
    def prompt(cls) -> str:
        return prompts.WEBSEARCH_PROMPT

    @classmethod
    def prompt_for(cls, user_id: int, contact_id: int, conversation_id: int, loop: bool = False) -> str:
        """#265 includes the user's websearch location only for WebsearchTool (never in scene context or subclasses)"""
        if cls is not WebsearchTool:
            return super().prompt_for(user_id, contact_id, conversation_id, loop=loop)
        location = UserLocation.for_user(cls.db, user_id) if cls.db is not None and user_id is not None else None
        if not location:
            return cls.prompt()
        return cls.prompt() + prompts.WEBSEARCH_LOCATION_PART.format(location=location)
