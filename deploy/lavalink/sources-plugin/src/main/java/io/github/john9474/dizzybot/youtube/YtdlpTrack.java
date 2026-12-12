package io.github.john9474.dizzybot.youtube;

import com.github.topi314.lavasrc.ExtendedAudioTrack;
import com.github.topi314.lavasrc.ytdlp.YtdlpAudioTrack;
import com.sedmelluq.discord.lavaplayer.container.matroska.MatroskaAudioTrack;
import com.sedmelluq.discord.lavaplayer.container.mpeg.MpegAudioTrack;
import com.sedmelluq.discord.lavaplayer.tools.ExceptionTools;
import com.sedmelluq.discord.lavaplayer.tools.JsonBrowser;
import com.sedmelluq.discord.lavaplayer.tools.Units;
import com.sedmelluq.discord.lavaplayer.track.AudioTrack;
import com.sedmelluq.discord.lavaplayer.track.playback.LocalAudioTrackExecutor;
import java.io.IOException;
import java.net.URI;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

final class YtdlpTrack extends YtdlpAudioTrack {
  private static final Logger log = LoggerFactory.getLogger(YtdlpTrack.class);
  private final YtdlpSource source;

  YtdlpTrack(ExtendedAudioTrack track, YtdlpSource source) {
    super(
        track.getInfo(),
        track.getAlbumName(),
        track.getAlbumUrl(),
        track.getArtistUrl(),
        track.getArtistArtworkUrl(),
        track.getPreviewUrl(),
        track.isPreview(),
        source);
    this.source = source;
  }

  static long availabilityDelay(JsonBrowser json, long nowMillis) throws IOException {
    String value = json.get("available_at").text();
    double available;
    try {
      available = value == null ? 0 : Double.parseDouble(value);
    } catch (NumberFormatException error) {
      throw new IOException("yt-dlp returned an invalid audio availability time.", error);
    }
    if (!Double.isFinite(available) || available < 0) {
      throw new IOException("yt-dlp returned an invalid audio availability time.");
    }
    double delay = available * 1000 - nowMillis;
    if (delay > 30_000) {
      throw new IOException("YouTube audio is not available within 30 seconds.");
    }
    return (long) Math.max(0, Math.ceil(delay));
  }

  @Override
  public void process(LocalAudioTrackExecutor executor) throws Exception {
    if (trackInfo.isStream) {
      super.process(executor);
      return;
    }
    var nativeTrack = source.nativeTrack(trackInfo);
    if (nativeTrack != null) {
      try {
        nativeTrack.setUserData(getUserData());
        processDelegate(nativeTrack, executor);
        return;
      } catch (Exception error) {
        // Never restart a partly heard song or turn a requested stop into a fallback.
        if (executor.getAudioBuffer().hasReceivedFrames()
            || Thread.currentThread().isInterrupted()
            || ExceptionTools.findDeepException(error, InterruptedException.class) != null)
          throw error;
        Throwable cause = error;
        while (cause.getCause() != null) cause = cause.getCause();
        log.info(
            "Native YouTube playback unavailable for {}; falling back to yt-dlp: {}",
            trackInfo.identifier,
            cause.toString());
      }
    }
    var json = source.extract(trackInfo.uri);
    long delay = availabilityDelay(json, System.currentTimeMillis());
    if (delay > 0) Thread.sleep(delay);
    var uri = new URI(json.get("url").text());
    String format = json.get("ext").text();
    String protocol = json.get("protocol").text();
    if (!("webm".equals(format) || "m4a".equals(format) || "mp4".equals(format))
        || (protocol != null && !"https".equals(protocol) && !"http".equals(protocol))) {
      throw new IOException("yt-dlp did not return a direct WebM or MP4 audio stream.");
    }
    try (var http = source.getHttpInterface();
        var stream =
            new YoutubeMediaStream(
                http,
                uri,
                json.get("filesize").asLong(Units.CONTENT_LENGTH_UNKNOWN),
                json.get("http_headers"))) {
      if ("webm".equals(format)) {
        processDelegate(new MatroskaAudioTrack(trackInfo, stream), executor);
      } else {
        processDelegate(new MpegAudioTrack(trackInfo, stream), executor);
      }
    }
  }

  @Override
  protected AudioTrack makeShallowClone() {
    return new YtdlpTrack(this, source);
  }
}
