package com.finscope.service.marketlive;

import com.finscope.domain.marketlive.MinuteLine;
import com.finscope.domain.marketlive.MinuteSample;
import com.finscope.domain.marketlive.PulseHeadline;
import com.finscope.domain.marketlive.PulseHeadline.Mark;
import com.finscope.domain.marketlive.PulseHeadline.Match;
import com.finscope.domain.marketlive.PulseHeadline.Mention;
import com.finscope.domain.marketlive.PulseNews.Link;
import com.finscope.domain.marketlive.PulseTrack;
import org.junit.jupiter.api.Test;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import static com.finscope.common.enums.marketlive.NewsTiming.*;
import static org.junit.jupiter.api.Assertions.*;

class NewsResponseTest {
    private final LocalDate day = LocalDate.of(2026, 12, 16);
    private final MinuteLine chip = line("bk_A");
    private final MinuteLine index = line("sh000300");

    private MinuteLine line(String code) {
        var line = new MinuteLine(code, code, day, 100, new TreeMap<>());
        for (int t = 570; t <= 900; t++) {
            if (MinuteLine.tradingMinute(t)) {
                double price = t <= 600 || code.equals("sh000300") ? 100 : t <= 610 ? 101 : 99;
                line.bars().put(t, new MinuteLine.Bar(price, 10d));
            }
        }
        return line;
    }

    private Match news(int t) {
        var seen = day.atStartOfDay().plusMinutes(t);
        var h = new PulseHeadline("a", "甲", "半导体", null, false, seen.minusMinutes(5), seen, seen);
        return new Match(h, t, "产业及公司", List.of(new Mention("bk_A", "半导体", "芯片", "关键词")));
    }

    private NewsResponse engine(int... triggers) {
        var tracks = new ArrayList<PulseTrack>();
        for (int t : triggers) {
            tracks.add(new PulseTrack(t, "bk_A", "半导体", "启动", 1, null, null, null, null));
        }
        var prices = new PulseEngine(Map.of("bk_A", chip, "sh000300", index), Map.of(), 1);
        return new NewsResponse(prices, tracks);
    }

    private Link result(NewsResponse response, int t, int end) {
        return response.read(end, 5, 1, false, List.of(news(t))).stories().getFirst().links().getFirst();
    }

    @Test
    void keepsBothSidesAndNeverCallsAnOverlappingWindowNewsFirst() {
        var two = result(engine(596, 582, 610, 612), 600, 615);
        assertEquals(PRICE_FIRST, two.timing());
        assertEquals(596, two.prior().minute());
        assertEquals(610, two.next().minute());
        assertEquals(SAME_MINUTE, result(engine(600), 600, 605).timing());
        assertEquals(OVERLAP, result(engine(604), 600, 605).timing());
        assertEquals(NEWS_FIRST, result(engine(605), 600, 605).timing());
        assertEquals(QUIET, result(engine(569, 631), 600, 660).timing());
    }

    @Test
    void hidesFutureResponsesAndSeparatesBreaksFromMissingMinutes() {
        var early = result(engine(605), 600, 604);
        assertEquals(WAITING, early.timing());
        assertNull(early.next());
        assertNull(early.five());
        var later = result(engine(605), 600, 615);
        assertEquals(1, later.five().excess());
        assertEquals(-1, later.fifteen().move());
        assertNull(later.thirty());
        var lunch = result(engine(782), 689, 785);
        assertEquals(SHORT_SESSION, lunch.timing());
        assertNull(lunch.next());
        assertNotNull(lunch.five());
        assertNull(result(engine(), 781, 790).before());
        chip.bars().remove(602);
        var gap = result(engine(), 600, 630);
        assertEquals(MISSING, gap.timing());
        assertNull(gap.five());
        assertNull(gap.thirty());
    }

    @Test
    void comparesOnlyCompletePeerIntervalsAndNeverMakesPeersHeadlineMatches() {
        var rows = new HashMap<String, MinuteLine>();
        for (String name : List.of("半导体", "元件", "消费电子", "电池", "银行", "光学光电子")) {
            String code = name.equals("半导体") ? "bk_A" : "bk_" + name;
            rows.put(code, new MinuteLine(code, name, day, 100, line(code).bars()));
        }
        rows.get("bk_元件").bars().remove(612);
        var response = new NewsResponse(new PulseEngine(rows, Map.of(), 6), List.of());
        assertNull(response.read(614, 5, 1, false, List.of(news(600))).stories().getFirst().comparison());
        var story = response.read(615, 5, 1, false, List.of(news(600))).stories().getFirst();
        assertEquals(1, story.links().size());
        assertEquals(5, story.comparison().down());
        assertEquals(-1, story.comparison().median());
        assertEquals(2, story.comparison().peers().size());
    }

    @Test
    void usesPairedHistoryForTheExactInstrumentAndTopicWithIndependentSampleCounts() {
        var past = new HashMap<LocalDate, Map<String, MinuteSample>>();
        var marks = new ArrayList<Mark>();
        for (int i = 1; i <= 6; i++) {
            var d = day.minusDays(i);
            past.put(d, Map.of("bk_A", MinuteSample.from(chip), "sh000300", MinuteSample.from(index)));
            marks.addAll(NewsResponse.marks(d, List.of(news(600))));
        }
        past.get(day.minusDays(1)).get("sh000300").prices()[33] = 0;
        var response = engine();
        response.compare(marks.subList(0, 5), past);
        assertEquals(4, result(response, 600, 601).history().count());
        assertNull(result(response, 600, 601).history().median());
        response.compare(marks, past);
        var history = result(response, 600, 601).history();
        assertEquals(5, history.count());
        assertEquals(-1, history.excess());
        assertEquals(0, history.up());
    }
}
