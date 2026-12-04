/* Shared by the dashboard and toolbar. The native host independently validates URLs. */
const SOURCE_NAMES = { youtube: "YouTube", instagram: "Instagram", tiktok: "TikTok", vimeo: "Vimeo", reddit: "Reddit", x: "X" };
const YOUTUBE_HOSTS = new Set(["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"]);
const YOUTUBE_SHORT_HOSTS = new Set(["youtu.be", "www.youtu.be"]);
const INSTAGRAM_HOSTS = new Set(["instagram.com", "www.instagram.com", "m.instagram.com"]);
const TIKTOK_HOSTS = new Set(["tiktok.com", "www.tiktok.com", "m.tiktok.com"]);
const TIKTOK_SHORT_HOSTS = new Set(["vm.tiktok.com", "vt.tiktok.com"]);
const VIMEO_HOSTS = new Set(["vimeo.com", "www.vimeo.com"]);
const REDDIT_HOSTS = new Set(["reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "m.reddit.com"]);
const REDDIT_SHORT_HOSTS = new Set(["redd.it", "v.redd.it"]);
const X_HOSTS = new Set(["x.com", "www.x.com", "m.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "m.twitter.com", "mobile.twitter.com"]);
function matchPatterns(hosts, paths) {
  return [...hosts].flatMap(host => paths.map(path => `*://${host}${path}`));
}

const instagramPaths = ["p", "reel", "reels", "tv"].flatMap(kind => [`/${kind}/*`, `/*/${kind}/*`]);
const vimeoPaths = [..."0123456789"].map(digit => `/${digit}*`);
const SOURCE_URL_PATTERNS = [
  ...matchPatterns(YOUTUBE_HOSTS, ["/watch*", "/playlist*", "/shorts/*", "/live/*", "/embed/*"]),
  ...matchPatterns(YOUTUBE_SHORT_HOSTS, ["/*"]),
  ...matchPatterns(INSTAGRAM_HOSTS, [...instagramPaths, "/share/*"]),
  ...matchPatterns(TIKTOK_HOSTS, ["/@*/video/*", "/@*/photo/*", "/t/*"]),
  ...matchPatterns(TIKTOK_SHORT_HOSTS, ["/*"]),
  ...matchPatterns(VIMEO_HOSTS, [...vimeoPaths, "/channels/*/*", "/groups/*/videos/*", "/showcase/*/video/*"]),
  "*://player.vimeo.com/video/*",
  ...matchPatterns(REDDIT_HOSTS, ["/r/*/comments/*", "/comments/*", "/r/*/s/*"]),
  ...matchPatterns(REDDIT_SHORT_HOSTS, ["/*"]),
  ...matchPatterns(X_HOSTS, ["/*/status/*", "/i/web/status/*"]),
];

function parseMediaUrl(input) {
  if (typeof input !== "string") return null;
  const value = input.trim();
  if (value.length > 4096 || /[\s\x00-\x1f\\]/.test(value)) return null;
  const match = /^https?:\/\/([^/?#]+)([^?#]*)/i.exec(value);
  if (!match || match[1].includes("@")) return null;
  let url;
  try { url = new URL(value); } catch { return null; }
  if (url.port && url.port !== "80" && url.port !== "443") return null;
  const host = url.hostname;
  const pathname = match[2] || "/";
  const source = (platform, kind, defaultMode = "video") => ({ url: value, platform, kind, defaultMode });

  if (YOUTUBE_HOSTS.has(host) || YOUTUBE_SHORT_HOSTS.has(host)) {
    let videoId = null;
    const playlistId = url.searchParams.getAll("list").find(Boolean) || null;
    if (YOUTUBE_SHORT_HOSTS.has(host)) videoId = pathname.replace(/^\/+|\/+$/g, "");
    else if (pathname === "/watch") videoId = url.searchParams.getAll("v").find(Boolean) || null;
    else if (pathname !== "/playlist") {
      const videoPath = /^\/(?:shorts|live|embed)\/([A-Za-z0-9_-]+)\/?$/.exec(pathname);
      if (!videoPath) return null;
      videoId = videoPath[1];
    }
    if (videoId !== null && !/^[A-Za-z0-9_-]{11}$/.test(videoId)) return null;
    if (playlistId !== null && !/^[A-Za-z0-9_-]{2,200}$/.test(playlistId)) return null;
    if (videoId) return source("youtube", "video");
    return playlistId ? source("youtube", "playlist") : null;
  }

  if (INSTAGRAM_HOSTS.has(host)) {
    if (/^\/share\/(?:(?:p|reel|reels|tv)\/)?[A-Za-z0-9_-]{1,100}\/?$/.test(pathname)) {
      return source("instagram", "share", "post");
    }
    const post = /^\/(?:[A-Za-z0-9._]+\/)?(p|reel|reels|tv)\/([A-Za-z0-9_-]{1,100})\/?$/.exec(pathname);
    if (post && post[2] !== "audio") return post[1] === "p" ? source("instagram", "post", "post") : source("instagram", "video");
  }

  if (TIKTOK_SHORT_HOSTS.has(host) && /^\/[A-Za-z0-9_]{1,100}\/?$/.test(pathname)) {
    return source("tiktok", "short", "post");
  }
  if (TIKTOK_HOSTS.has(host)) {
    if (/^\/t\/[A-Za-z0-9_]{1,100}\/?$/.test(pathname)) return source("tiktok", "short", "post");
    const post = /^\/@[A-Za-z0-9._-]*\/(video|photo)\/\d{1,30}\/?$/.exec(pathname);
    if (post) return post[1] === "photo" ? source("tiktok", "photo", "post") : source("tiktok", "video");
  }

  if (host === "player.vimeo.com" || VIMEO_HOSTS.has(host)) {
    const hash = url.searchParams.getAll("h").find(Boolean);
    if (hash && !/^[A-Fa-f0-9]{10}$/.test(hash)) return null;
    const validPath = host === "player.vimeo.com"
      ? /^\/video\/\d{1,20}\/?$/.test(pathname)
      : /^\/\d{1,20}(?:\/[A-Fa-f0-9]{10})?\/?$/.test(pathname) ||
        /^\/(?:channels\/[A-Za-z0-9_-]+|groups\/[A-Za-z0-9_-]+\/videos|showcase\/\d{1,20}\/video)\/\d{1,20}\/?$/.test(pathname);
    return validPath ? source("vimeo", "video") : null;
  }

  if (REDDIT_SHORT_HOSTS.has(host) && /^\/[A-Za-z0-9]{1,16}\/?$/.test(pathname)) {
    return source("reddit", "video");
  }
  if (REDDIT_HOSTS.has(host) && (
    /^\/(?:r\/[A-Za-z0-9_]{1,32}\/)?comments\/[A-Za-z0-9]{1,16}(?:\/[A-Za-z0-9_-]+)?\/?$/.test(pathname) ||
    /^\/r\/[A-Za-z0-9_]{1,32}\/s\/[A-Za-z0-9_-]{1,100}\/?$/.test(pathname)
  )) {
    return source("reddit", "video");
  }

  if (X_HOSTS.has(host) && /^\/(?:[A-Za-z0-9_]{1,32}|i\/web)\/status\/\d{1,25}(?:\/(?:video|photo)\/[1-9]\d{0,2})?\/?$/.test(pathname)) {
    return source("x", "video");
  }
  return null;
}
