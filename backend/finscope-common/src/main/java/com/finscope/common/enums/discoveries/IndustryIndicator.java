package com.finscope.common.enums.discoveries;

import static com.finscope.common.enums.discoveries.IndustryFeed.*;

/** Stable on-disk IDs. Never reuse an ID for another instrument or unit. */
public enum IndustryIndicator {
    LITHIUM(1, FUTURES, "LC0", "碳酸锂", "元/吨", "能源金属"),
    COPPER(2, FUTURES, "CU0", "沪铜", "元/吨", "工业金属"),
    ALUMINIUM(3, FUTURES, "AL0", "沪铝", "元/吨", "工业金属"),
    IRON(4, FUTURES, "I0", "铁矿石", "元/吨", "钢铁"),
    REBAR(5, FUTURES, "RB0", "螺纹钢", "元/吨", "钢铁"),
    OIL(6, FUTURES, "SC0", "原油", "元/桶", "油气开采及服务"),
    LITHIUM_STOCK(7, WARRANT, "lc", "碳酸锂", "原值", "能源金属"),
    COPPER_STOCK(8, WARRANT, "CU", "沪铜", "原值", "工业金属"),
    ALUMINIUM_STOCK(9, WARRANT, "AL", "沪铝", "原值", "工业金属"),
    REBAR_STOCK(10, WARRANT, "RB", "螺纹钢", "原值", "钢铁"),
    BDI(11, FREIGHT, "EMI00107664", "干散货运价 BDI", "点", "港口航运"),
    BPI(12, FREIGHT, "EMI00107665", "巴拿马型运价 BPI", "点", "港口航运");

    public final int id;
    public final IndustryFeed feed;
    public final String symbol;
    public final String label;
    public final String unit;
    public final String sector;

    IndustryIndicator(int id, IndustryFeed feed, String symbol, String label, String unit, String sector) {
        this.id = id;
        this.feed = feed;
        this.symbol = symbol;
        this.label = label;
        this.unit = unit;
        this.sector = sector;
    }
}
