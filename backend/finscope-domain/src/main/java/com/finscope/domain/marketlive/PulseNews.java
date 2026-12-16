package com.finscope.domain.marketlive;

import com.finscope.common.enums.marketlive.NewsTiming;
import com.finscope.domain.marketlive.PulseHeadline.Mention;
import com.finscope.domain.marketlive.PulseTrack.Outcome;

import java.util.List;

public record PulseNews(int scanned, boolean truncated, List<Story> stories) {
    public record Story(String id, String source, String title, String url, String kind,
                        String published, String seen, String visible, int anchor, List<Link> links,
                        Comparison comparison) {}

    public record Comparison(int count, int up, int down, double median, List<Peer> peers) {}

    public record Peer(String code, String name, double move) {}

    public record Link(Mention mention, NewsTiming timing, Trigger prior, Trigger next,
                       Outcome before, Outcome five, Outcome fifteen, Outcome thirty, History history) {}

    public record Trigger(int minute, String phase, double move) {}

    public record History(int count, int minimum, Integer up, Double median, Double excess) {}
}
