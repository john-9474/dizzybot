package io.github.john9474.dizzybot.soundcloud;

import com.sedmelluq.discord.lavaplayer.source.soundcloud.DefaultSoundCloudFormatHandler;
import com.sedmelluq.discord.lavaplayer.source.soundcloud.SoundCloudTrackFormat;
import java.util.List;
import java.util.Locale;

/** Add SoundCloud's fMP4/AAC HLS format, retaining the upstream legacy formats. */
final class AacFormatHandler extends DefaultSoundCloudFormatHandler {
  static final String PREFIX = "A:";

  private static boolean isAac(SoundCloudTrackFormat format) {
    String mime = format.getMimeType().toLowerCase(Locale.ROOT).replace(" ", "");
    return "hls".equals(format.getProtocol())
        && (mime.equals("audio/mp4") || mime.startsWith("audio/mp4;codecs=\"mp4a."));
  }

  @Override
  public SoundCloudTrackFormat chooseBestFormat(List<SoundCloudTrackFormat> formats) {
    return formats.stream()
        .filter(AacFormatHandler::isAac)
        .findFirst()
        .orElseGet(() -> chooseLegacyFormat(formats));
  }

  private SoundCloudTrackFormat chooseLegacyFormat(List<SoundCloudTrackFormat> formats) {
    try {
      return super.chooseBestFormat(formats);
    } catch (RuntimeException error) {
      // LavaPlayer 2.2.6 reports unsupported formats with an untyped exception.
      if (!"Did not detect any supported formats".equals(error.getMessage())) throw error;
      throw new UnsupportedFormat(error);
    }
  }

  static final class UnsupportedFormat extends RuntimeException {
    UnsupportedFormat(RuntimeException cause) {
      super(cause.getMessage(), cause);
    }
  }

  @Override
  public String buildFormatIdentifier(SoundCloudTrackFormat format) {
    return isAac(format) ? PREFIX + format.getLookupUrl() : super.buildFormatIdentifier(format);
  }
}
