# DizzyBot audio sources

This bundled plugin extends the pinned LavaPlayer/LavaSrc sources for SoundCloud, Spotify and YouTube.
Its jar includes no copies of those libraries. Disable the original SoundCloud, LavaSrc yt-dlp and Spotify
registrations as shown in `../application.yml` so each source name is registered exactly once.

## YouTube media playback

The bundled yt-dlp source retains LavaSrc's searches, playlists, source name and encoded-track
format. Finite tracks use bounded 1 MiB HTTP `Range` headers, including the first request, instead
of appending `range` to signed media URLs. The reader preserves yt-dlp's playback headers and
supports chunk transitions, backward/forward seeking and unknown file sizes. This addresses
[LavaSrc #345](https://github.com/topi314/LavaSrc/issues/345), which also affects Spotify mirrors.

Playback waits for yt-dlp's `available_at` timestamp when present (at most 30 seconds); opening
some newly issued URLs immediately returns 403. WebM and MP4/M4A use the existing LavaPlayer
decoders. Live playback continues through LavaSrc. Provider restrictions can still reject videos.
Both audio images include this source; rebuild the audio or standalone image to apply the change.

Search and single-video metadata processes have a 15-second deadline; playlist imports allow
60 seconds, and finite-track playback extraction allows 20 seconds. These waits are interruptible
and kill the extractor and its children on cancellation or timeout, so a hung request cannot
permanently occupy a LavaPlayer loader thread. Standard error is kept separate from JSON output.
Playback extraction always disables playlist expansion.
Failed searches still pass through LavaSrc's provider fallback, including SoundCloud.

The bot prepares the next queued YouTube/Spotify/Apple Music/TIDAL track about 45 seconds before
the current track ends. An internal `dizzybot:prepare:<encoded>` load request runs the existing
mirror resolver, extracts the selected YouTube stream, and waits for its availability in the
background. No audio is played or saved. The bot retains one prepared mirror per guild; the
plugin retains at most 128 extraction results for two minutes and consumes them at playback.
Queue edits, stopping and disconnecting cancel the background task. Old or failed preparations
fall back to normal loading. A late skip or the first song can still require a cold extraction.
Searches request one result because the bot and mirror resolver use only the first result.

The stuck threshold is 30 seconds, reduced from 90 seconds. Background preparation removes the
normal between-song startup work; the threshold is only a recovery bound, not a latency fix.
Rebuild both bot and audio images (or the standalone image) to enable preparation. Extraction
failures log the identifier and elapsed time.

Track events use per-playback identifiers in Lavalink `userData` to retain queue identity.
The encoded track includes its current position, so its value at natural completion differs
from its value at loading. The bot accepts those valid ends and rejects events from replaced
attempts, including repeated occurrences of the same song. Natural ends are logged explicitly.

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
`FINISHED`; the check prints first-frame latency and decoded frame counts. Add
`-Ddizzybot.spotifyPlaybackPrepared=true` to check prepared playback, or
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
