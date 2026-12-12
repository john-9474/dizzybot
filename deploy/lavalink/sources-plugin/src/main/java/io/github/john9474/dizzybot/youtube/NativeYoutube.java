package io.github.john9474.dizzybot.youtube;

import com.sedmelluq.discord.lavaplayer.tools.io.HttpInterface;
import com.sedmelluq.discord.lavaplayer.track.*;
import com.sedmelluq.discord.lavaplayer.track.playback.LocalAudioTrackExecutor;
import dev.lavalink.youtube.YoutubeAudioSourceManager;
import dev.lavalink.youtube.clients.ClientConfig;
import dev.lavalink.youtube.clients.Ios;
import java.io.IOException;
import java.util.function.Consumer;
import java.util.function.Function;
import org.apache.http.client.config.RequestConfig;
import org.apache.http.impl.client.HttpClientBuilder;

/** Native current-track loading; no subprocess, lookahead, or signed-media cache. */
class NativeYoutube {
  // Keep the normal library load/play lifecycle and its browser search state separate.
  private final YoutubeAudioSourceManager metadata = new YoutubeAudioSourceManager(new VisionOs());
  private final YoutubeAudioSourceManager playback = new YoutubeAudioSourceManager(new VisionOs());

  AudioItem load(String identifier) {
    return metadata.loadItem(null, new AudioReference(identifier, null));
  }

  InternalAudioTrack track(AudioTrackInfo info) {
    return new DelegatedAudioTrack(info) {
      @Override
      public void process(LocalAudioTrackExecutor executor) throws Exception {
        var loaded =
            playback.loadItem(
                null,
                new AudioReference("https://www.youtube.com/watch?v=" + info.identifier, null));
        if (!(loaded instanceof InternalAudioTrack actual)) {
          throw new IOException("Native YouTube source could not load the selected video.");
        }
        actual.setUserData(getUserData());
        processDelegate(actual, executor);
      }

      @Override
      protected AudioTrack makeShallowClone() {
        return track(info);
      }

      @Override
      public com.sedmelluq.discord.lavaplayer.source.AudioSourceManager getSourceManager() {
        return playback;
      }
    };
  }

  void configureRequests(Function<RequestConfig, RequestConfig> configurator) {
    metadata.getHttpInterfaceManager().configureRequests(configurator);
    playback.getHttpInterfaceManager().configureRequests(configurator);
  }

  void configureBuilder(Consumer<HttpClientBuilder> configurator) {
    metadata.getHttpInterfaceManager().configureBuilder(configurator);
    playback.getHttpInterfaceManager().configureBuilder(configurator);
  }

  void shutdown() {
    metadata.shutdown();
    playback.shutdown();
  }

  /** Public client used by the previously fast extractor, handled by the native library. */
  private static final class VisionOs extends Ios {
    @Override
    protected ClientConfig getBaseClientConfig(HttpInterface http) {
      return new ClientConfig()
          .withClientName("VISIONOS")
          .withClientField("clientVersion", "1.02")
          .withClientField("deviceMake", "Apple")
          .withClientField("deviceModel", "RealityDevice17,1")
          .withClientField("osName", "visionOS")
          .withClientField("osVersion", "26.5.23O471")
          .withUserAgent(
              "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 "
                  + "(KHTML, like Gecko) Version/26.0 Safari/605.1.15");
    }

    @Override
    public String getIdentifier() {
      return "VISIONOS";
    }

    @Override
    public String getPlayerParams() {
      return null;
    }
  }
}
