package com.finscope.domain.marketlive;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.List;

/** Only first editions. Later edits are never attributed to the initial arrival. */
public record PulseHeadline(String id, String source, String title, String url, boolean announcement,
                            LocalDateTime published, LocalDateTime seen, LocalDateTime detected) {
    public LocalDateTime visible() {
        var arrival = detected.isAfter(seen) ? detected : seen;
        return published != null && published.isAfter(arrival) ? published : arrival;
    }

    public record Mention(String code, String name, String topic, String evidence) {}

    public record Match(PulseHeadline headline, int anchor, String kind, List<Mention> mentions) {}

    /** One first observation per day, instrument and subject. Does not retain the original article. */
    public record Mark(LocalDate day, String code, String subject, int anchor) {}
}
