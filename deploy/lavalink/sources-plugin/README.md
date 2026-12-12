# DizzyBot audio sources

This bundled plugin extends the pinned LavaPlayer/LavaSrc sources for SoundCloud, Spotify and YouTube.
Its jar includes no copies of those libraries. Disable the original SoundCloud, LavaSrc yt-dlp and Spotify
registrations as shown in `../application.yml` so each source name is registered exactly once.

## YouTube media playback

The bundled source retains LavaSrc's `youtube` source name and encoded-track format. Normal
searches and finite playback use youtube-source 1.18.2 with the public VISIONOS client used by
our previously fast yt-dlp route. Search and playback use separate HTTP contexts to keep browser
search state separate from media loading. This path does not start a subprocess,
wait for TV-client availability, prepare queued tracks, or cache signed media URLs.
The disabled `youtube-plugin` registration supplies the library; only the bundled source is
registered for `youtube`. Do not enable the plugin's own source alongside it.

If native playback fails before producing audio, the source falls back to the pinned yt-dlp.
It never restarts a partly heard song or treats cancellation as a reason to retry. Videos that
require this fallback can still start more slowly. Native metadata failures also fall back;
large playlists continue through yt-dlp's bounded playlist loader.

Fallback finite tracks use bounded 1 MiB HTTP `Range` headers, including the first request,
instead of appending `range` to signed media URLs. The reader preserves yt-dlp's playback headers
and supports chunk transitions, seeking and unknown file sizes. This addresses
[LavaSrc #345](https://github.com/topi314/LavaSrc/issues/345). WebM and MP4/M4A use the existing
LavaPlayer decoders. Live playback continues through LavaSrc.

Fallback playback honours `available_at` (at most 30 seconds), because TV-client media URLs can
return 403 before that time. yt-dlp search/single-video metadata processes have a 15-second
wall-clock deadline; playlist imports allow 60 seconds and playback extraction allows 20 seconds.
These waits are interruptible and kill the extractor and its children on cancellation or timeout.
Standard error stays separate from JSON. Playback extraction disables playlist expansion.
The Lavalink stuck threshold remains a 30-second recovery bound.

Track events use per-playback identifiers in Lavalink `userData` to retain queue identity.
Encoded tracks include their current position, so natural-end encodings differ from load-time
encodings. The bot accepts those ends and rejects delayed events from replaced attempts,
including repeated occurrences of the same song. Natural ends are logged explicitly.

Rebuild both bot and audio images (or the standalone image) when upgrading from the version with
next-track preparation. Provider restrictions can still reject individual videos.

## Public Spotify playlists

The source also accepts Spotify's renamed Web API playlist fields (`items` in playlist
metadata and `item` in each playlist entry). It supplies the legacy aliases expected by
LavaSrc so successful API responses still import tracks and report the correct total.
Legacy responses, pagination, unavailable entries, episode/local-file filtering, and mirroring
continue through LavaSrc's existing loader.

The Spotify source retains LavaSrc 4.8.3's metadata loading, mirroring, and encoded-track format.
When the official playlist API denies access (401/403), or LavaSrc rejects a Spotify-generated
playlist for anonymous tokens, it reads the public embed's anonymous session and requests successive
100-item pages from the web player's GraphQL endpoint. It checks playlist
identity and item counts, preserves order and duplicate tracks, and rejects failed or incomplete
pages. The configured `playlistLoadLimit` still bounds the number of pages (five by default).
Episodes, local files, and unavailable metadata are skipped. No preview audio is used.

Only public metadata is fetched, with a separate cookieless HTTP client. No account cookies,
third-party token servers, or additional Python dependencies are required. The web-player endpoint
and persisted-query hash are undocumented and may change; keep the optional live regression check
when updating Spotify support:

```sh
mvn -B -ntp -f deploy/lavalink/sources-plugin/pom.xml -Ddizzybot.spotifyLive=true test
```

That check imports the public `classic bangers x` playlist and the Spotify-generated playlist
`37i9dQZF1DX7F6T2n2fegs` without account credentials. It requires more than 100 tracks from the first
playlist but does not pin exact counts because the playlists may change. Required CI tests use
synthetic, deterministic responses, including LavaSrc's generated-playlist rejection.
When `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET` are set in the test process environment,
the live check also imports `2BLGhucVxbonIE8RbUZrYJ` through the Web API to check renamed
playlist fields and pagination. This additional test skips when credentials are absent.

With the image's `yt-dlp` and Deno binaries available, add `-Ddizzybot.spotifyPlaybackLive=true`
to check that an imported track survives encoding/cloning and produces audio through the YouTube
mirror. Override the executable location with `-Ddizzybot.ytdlpPath=...` when needed.
Use `-Ddizzybot.spotifyPlaybackPlaylistId=2BLGhucVxbonIE8RbUZrYJ`
and `-Ddizzybot.spotifyPlaybackTracks=7` to exercise successive tracks from the reported stalled
playlist. Each track is restored from its encoding and cloned, then consumed through natural
`FINISHED` and also checks immediate skips without lookahead. The check prints first-frame latency
and decoded frame counts. Add `-Ddizzybot.requireFastPlayback=true` to require cold/skip startup
under three seconds for the selected tracks. Use
`-Ddizzybot.spotifyPlaybackTitles=Untouched|Be Sweet|Ain't It Fun` (quote this argument in your shell)
to select the songs from a specific report. These consume frames faster than real time and need
no Discord connection. The Python integration checks route nonzero-position end events through
the actual backend and guild queue to verify automatic advancement.

To check the three YouTube videos from the December 2026 sign-in failure reports, run
`mvn -B -ntp -f deploy/lavalink/sources-plugin/pom.xml -Ddizzybot.youtubeLive=true test`.
This optional check uses the deployment's format selector to decode each video through natural
completion, including the combined MP4 fallback when an audio-only stream is unavailable. It needs the
pinned yt-dlp executable and Deno on `PATH`; `-Ddizzybot.ytdlpPath=...` overrides the executable.
Provider restrictions can make these live checks fail even when deterministic tests pass.

## SoundCloud AAC

This plugin adds SoundCloud's AAC/fMP4 HLS streams to the LavaPlayer version shipped by Lavalink
4.2.2. Both DizzyBot audio images compile and include it. It uses Lavalink's public source-plugin
interface; the original `lavalink.server.sources.soundcloud` must be `false` to avoid registering
two sources with the same name. The existing search and preview-filter settings still apply.

The plugin reuses the upstream SoundCloud metadata, URL, search, set, and client-ID loaders. It
adds one format identifier (`A:`), preserving the `soundcloud` source name and existing MP3/Opus
identifiers. Encoded tracks and playlist selections round-trip through Lavalink normally.

AAC playback reads the HLS initialization segment and successive MP4 fragments directly into
LavaPlayer's existing MP4 reader and AAC decoder. Seeking starts at the appropriate segment and
discards samples up to the requested time. Signed URLs are renewed every ten minutes without
changing the timeline. A separate, cookieless media client preserves CDN signatures: the upstream
API client would append `client_id` to SoundCloud's new CDN URLs and invalidate them.

No media files are saved, no external transcoder is invoked, and no credentials are added. This
implementation handles the finite, unencrypted fMP4 media playlists currently returned by
SoundCloud. It reports an error for encrypted media, byte ranges, discontinuities, changing
initialization segments, and master/live playlists rather than treating them as this format.

Build and run deterministic regression tests with Java 17+ and Maven 3.9.11:

```sh
mvn -B -ntp -f deploy/lavalink/sources-plugin/pom.xml verify
```

The artifact is `target/dizzybot-sources.jar` inside this directory. To check real SoundCloud
loading, audio decoding, segment transitions, seeking, natural completion, and replay:

```sh
mvn -B -ntp -f deploy/lavalink/sources-plugin/pom.xml -Ddizzybot.live=true test
```

The optional live test uses `https://soundcloud.com/mtrn/chavvy-wobblaz` by default. Override it
with `-Ddizzybot.liveUrl=...` using an AAC track longer than 90 seconds. It consumes Opus frames in
memory and needs neither a Discord token nor a voice connection. It is excluded from required CI
because provider availability is nondeterministic.

When updating Lavalink, review its LavaPlayer version and the source-plugin API, run the Java tests
and optional live check, and verify that `/v4/info` lists this plugin and exactly one `soundcloud`
and `spotify` source alongside LavaSrc. The plugin deliberately supplies no copy of LavaPlayer,
LavaSrc, or Spring in its jar. Retire each extension when upstream supplies equivalent support.
