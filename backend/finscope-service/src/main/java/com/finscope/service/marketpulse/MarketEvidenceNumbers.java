package com.finscope.service.marketpulse;

import com.finscope.common.enums.marketpulse.MarketAiFailureCode;
import com.finscope.domain.marketpulse.ai.MarketAiFact;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.Collection;
import java.util.HashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 日期按引用的交易日匹配，不允许把年月日、均线周期或金额挪作收益率。 */
final class MarketEvidenceNumbers {
    private static final Pattern DATE = Pattern.compile(
            "(?<![0-9])(?:(?:(\\d{4})年)?(\\d{1,2})月(\\d{1,2})日|(\\d{4}-\\d{2}-\\d{2})(?!\\d))");
    private static final Pattern DECLINE = Pattern.compile(
            "(?:分别下跌|下跌|下挫|跌幅为|跌幅达)\\s*(\\d+(?:\\.\\d+)?%(?:[、和及]\\d+(?:\\.\\d+)?%)*)");
    private static final Pattern REFERENCE = Pattern.compile("(?<![A-Za-z0-9])F\\d+(?![A-Za-z0-9.%％])");
    private static final Pattern OUTFLOW = Pattern.compile("净流出\\s*(\\d+(?:\\.\\d+)?)\\s*亿元");
    private static final Pattern NUMBER = Pattern.compile("(MA)?([-+]?\\d+(?:\\.\\d+)?)\\s*(%|个百分点|万亿元|亿元|万元|元|日|天)?");

    private MarketEvidenceNumbers() {
    }

    private record Quantity(BigDecimal value, String unit) {
    }

    static void validate(String text, Collection<MarketAiFact> facts, String path) {
        Set<LocalDate> dates = new HashSet<>();
        Set<Quantity> available = new HashSet<>();
        for (var fact : facts) {
            dates.add(LocalDate.parse(fact.getBusinessDate()));
            available.addAll(quantities(fact.getLabel() + " " + fact.getValue()));
        }
        Matcher references = REFERENCE.matcher(text);
        while (references.find()) {
            if (facts.stream().noneMatch(fact -> references.group().equals(fact.getId()))) {
                throw new MarketAiValidationException(MarketAiFailureCode.INVALID_REFERENCE, path);
            }
        }
        Matcher matcher = DATE.matcher(references.replaceAll(" "));
        while (matcher.find()) {
            if (dates.stream().noneMatch(date -> matches(date, matcher))) {
                throw new MarketAiValidationException(MarketAiFailureCode.UNSUPPORTED_NUMBER, path);
            }
        }
        if (!available.containsAll(quantities(matcher.replaceAll(" ")))) {
            throw new MarketAiValidationException(MarketAiFailureCode.UNSUPPORTED_NUMBER, path);
        }
    }

    private static boolean matches(LocalDate date, Matcher matcher) {
        if (matcher.group(4) != null) {
            return date.toString().equals(matcher.group(4));
        }
        return (matcher.group(1) == null || date.getYear() == Integer.parseInt(matcher.group(1)))
                && date.getMonthValue() == Integer.parseInt(matcher.group(2))
                && date.getDayOfMonth() == Integer.parseInt(matcher.group(3));
    }

    private static Set<Quantity> quantities(String text) {
        String normalized = DECLINE.matcher(text.replace('％', '%').replace('−', '-'))
                .replaceAll(match -> match.group(1).replaceAll("(\\d+(?:\\.\\d+)?%)", "-$1"));
        normalized = OUTFLOW.matcher(normalized).replaceAll("净流入 -$1亿元");
        Matcher matcher = NUMBER.matcher(DATE.matcher(normalized).replaceAll(" "));
        Set<Quantity> values = new HashSet<>();
        while (matcher.find()) {
            String unit = matcher.group(3);
            if ((unit == null && matcher.group(1) != null) || "日".equals(unit) || "天".equals(unit)) {
                unit = "周期";
            }
            values.add(new Quantity(new BigDecimal(matcher.group(2)).stripTrailingZeros(), unit));
        }
        return values;
    }
}
