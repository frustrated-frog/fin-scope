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

    /** Map to a tradable minute. A print after a session has ended cannot use its closing price. */
    public int anchor(LocalDate day) {
        var at = visible();
        if (at.isAfter(day.atTime(15, 0))) {
            return MinuteLine.CLOSE + 1;
        }
        if (at.isBefore(day.atTime(9, 30))) {
            return MinuteLine.OPEN;
        }
        if (at.isAfter(day.atTime(11, 30)) && at.isBefore(day.atTime(13, 1))) {
            return MinuteLine.RESUME + 1;
        }
        return at.getHour() * 60 + at.getMinute();
    }

    public record Mention(String code, String name, String topic, String evidence) {}

    public record Match(PulseHeadline headline, int anchor, String kind, List<Mention> mentions) {}

    /** One first observation per day, instrument and subject. Does not retain the original article. */
    public record Mark(LocalDate day, String code, String subject, int anchor) {}
}
