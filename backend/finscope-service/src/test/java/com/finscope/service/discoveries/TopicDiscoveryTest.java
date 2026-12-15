package com.finscope.service.discoveries;

import com.finscope.domain.discoveries.DiscoveryTopic.Story;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class TopicDiscoveryTest {
    private Story story(String title, String body) {
        return new Story("2026-08-01T17:00", title, body, "test", null);
    }

    @Test
    void repeatedHeadlinesDoNotMultiplyAReadingOrConfuseUnits() {
        var story = story("伦铜库存减少300吨", "铜库存减少300吨，锌库存增加500吨");
        var result = TopicDigest.collect(List.of(story, story, story("伦铜库存增加", "锌库存增加20吨"),
                story("电池级碳酸锂期货下跌", "中间价报1200元/吨")), true);
        assertEquals(3, result.totals().get("2026-08-01"));
        assertTrue(result.truncated());
        assertEquals(1, result.topics().size());
        var copper = result.topics().getFirst();
        assertEquals(2, copper.stories().size());
        assertEquals(-300, copper.readings().getFirst().value());
        assertEquals(story, copper.readings().getFirst().story());
    }

    @Test
    void headlineWithoutMeasurementDoesNotBecomeAZeroObservation() {
        var result = TopicDigest.collect(List.of(story("波罗的海干散货运价指数下跌", "运价跌1%"),
                story("今日MMLC电池级碳酸锂（早盘）价格", "中间价报90000元/吨。"),
                story("美国非农就业数据", "非农就业")), false);
        assertEquals(90000, result.topics().getFirst().readings().getFirst().value());
        assertTrue(result.topics().get(1).readings().isEmpty());
        assertTrue(result.topics().getLast().macro());
        assertTrue(TopicDigest.collect(List.of(), false).topics().isEmpty());
    }
}
