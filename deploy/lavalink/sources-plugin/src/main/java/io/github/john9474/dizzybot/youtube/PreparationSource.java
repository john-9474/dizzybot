package io.github.john9474.dizzybot.youtube;

import com.github.topi314.lavasrc.mirror.MirroringAudioSourceManager;
import com.github.topi314.lavasrc.mirror.MirroringAudioTrack;
import com.sedmelluq.discord.lavaplayer.player.AudioPlayerManager;
import com.sedmelluq.discord.lavaplayer.source.AudioSourceManager;
import com.sedmelluq.discord.lavaplayer.tools.io.MessageInput;
import com.sedmelluq.discord.lavaplayer.tools.io.SeekableInputStream;
import com.sedmelluq.discord.lavaplayer.track.*;
import java.io.*;
import java.util.Base64;
import org.springframework.stereotype.Service;

/** An internal load request that prepares one track through the normal mirror resolver. */
@Service
public final class PreparationSource implements AudioSourceManager {
  public static final String PREFIX = "dizzybot:prepare:";

  @Override
  public String getSourceName() {
    return "dizzybot-preparation";
  }

  @Override
  public AudioItem loadItem(AudioPlayerManager manager, AudioReference reference) {
    if (!reference.identifier.startsWith(PREFIX)) return null;
    try {
      var bytes = Base64.getDecoder().decode(reference.identifier.substring(PREFIX.length()));
      var holder = manager.decodeTrack(new MessageInput(new ByteArrayInputStream(bytes)));
      if (holder == null || holder.decodedTrack == null) return AudioReference.NO_TRACK;
      AudioItem item = holder.decodedTrack;
      if (item instanceof MirroringAudioTrack mirror) {
        if (mirror.isPreview()) return AudioReference.NO_TRACK;
        item =
            ((MirroringAudioSourceManager) mirror.getSourceManager())
                .getResolver()
                .apply(new PreparationMirror(mirror, manager));
      }
      if (item instanceof AudioPlaylist playlist) {
        item =
            playlist.getTracks().isEmpty() ? AudioReference.NO_TRACK : playlist.getTracks().get(0);
      }
      if (item instanceof AudioTrack track
          && !track.getInfo().isStream
          && track.getSourceManager() instanceof YtdlpSource source) {
        source.prepare(track.getInfo().uri);
        return track;
      }
      return AudioReference.NO_TRACK;
    } catch (InterruptedException error) {
      Thread.currentThread().interrupt();
      throw new RuntimeException("Track preparation was cancelled.", error);
    } catch (IOException error) {
      throw new RuntimeException("Could not prepare the next track.", error);
    }
  }

  @Override
  public boolean isTrackEncodable(AudioTrack track) {
    return false;
  }

  @Override
  public void encodeTrack(AudioTrack track, DataOutput output) {
    throw new UnsupportedOperationException();
  }

  @Override
  public AudioTrack decodeTrack(AudioTrackInfo info, DataInput input) {
    throw new UnsupportedOperationException();
  }

  @Override
  public void shutdown() {}

  /** Preparation already runs on a loader thread; do not queue another loader and join it. */
  private static final class PreparationMirror extends MirroringAudioTrack {
    private final AudioPlayerManager manager;

    PreparationMirror(MirroringAudioTrack original, AudioPlayerManager manager) {
      super(
          original.getInfo(),
          null,
          null,
          null,
          null,
          null,
          false,
          (MirroringAudioSourceManager) original.getSourceManager());
      this.manager = manager;
    }

    @Override
    public AudioItem loadItem(String query) {
      return manager.loadItemSync(new AudioReference(query, null));
    }

    @Override
    protected InternalAudioTrack createAudioTrack(AudioTrackInfo info, SeekableInputStream stream) {
      throw new UnsupportedOperationException("Preparation does not play audio.");
    }

    @Override
    protected AudioTrack makeShallowClone() {
      throw new UnsupportedOperationException("Preparation does not create playable tracks.");
    }
  }
}
