// Offline Chinese Lunar Calendar, Solar Terms, and Holiday Helper (1900-2100)
// Zero external dependencies - works completely offline on LAN fnOS NAS.
(function (global) {
  const LUNAR_INFO = [
    0x04bd8,0x04ae0,0x0a570,0x054d5,0x0d260,0x0d950,0x16554,0x056a0,0x09ad0,0x055d2,
    0x04ae0,0x0a5b6,0x0a4d0,0x0d250,0x1d255,0x0b540,0x0d6a0,0x0ada2,0x095b0,0x14977,
    0x04970,0x0a4b0,0x0b4b5,0x06a50,0x06d40,0x1ab54,0x02b60,0x09570,0x052f2,0x04970,
    0x06566,0x0d4a0,0x0ea50,0x06e95,0x05ad0,0x02b60,0x186e3,0x092e0,0x1c8d7,0x0c950,
    0x0d4a0,0x1d8a6,0x0b550,0x056a0,0x1a5b4,0x025d0,0x092d0,0x0d2b2,0x0a950,0x0b557,
    0x06ca0,0x0b550,0x15355,0x04da0,0x0a5b0,0x14573,0x052b0,0x0a9a8,0x0e950,0x06aa0,
    0x0aea6,0x0ab50,0x04b60,0x0aae4,0x0a570,0x05260,0x0f263,0x0d950,0x05b57,0x056a0,
    0x096d0,0x04dd5,0x04ad0,0x0a4d0,0x0d4d4,0x0d250,0x0d558,0x0b540,0x0b6a0,0x195a6,
    0x095b0,0x049b0,0x0a974,0x0a4b0,0x0b27a,0x06a50,0x06d40,0x0af46,0x0ab60,0x09570,
    0x04af5,0x04970,0x064b0,0x074a3,0x0ea50,0x06b58,0x055c0,0x0ab60,0x096d5,0x092e0,
    0x0c960,0x0d954,0x0d4a0,0x0da50,0x07552,0x056a0,0x0abb7,0x025d0,0x092d0,0x0cab5,
    0x0a950,0x0b4a0,0x0baa4,0x0ad50,0x055d9,0x04ba0,0x0a5b0,0x15176,0x052b0,0x0a930,
    0x07954,0x06aa0,0x0ad50,0x05b52,0x04b60,0x0a6e6,0x0a4e0,0x0d260,0x0ea65,0x0d530,
    0x05aa0,0x076a3,0x096d0,0x04afb,0x04ad0,0x0a4d0,0x1d0b6,0x0d250,0x0d520,0x0dd45,
    0x0b5a0,0x056d0,0x055b2,0x049b0,0x0a577,0x0a4b0,0x0aa50,0x1b255,0x06d20,0x0ada0,
    0x14b63,0x09370,0x049f8,0x04970,0x064b0,0x168a6,0x0ea50,0x06b20,0x1a6c4,0x0aae0,
    0x0a2e0,0x0d2e3,0x0c960,0x0d557,0x0d4a0,0x0da50,0x05d55,0x056a0,0x0a6d0,0x055d4,
    0x052d0,0x0a9b8,0x0a950,0x0b4a0,0x0b6a6,0x0ad50,0x055a0,0x0aba4,0x0a5b0,0x052b0,
    0x0b273,0x06930,0x07337,0x06aa0,0x0ad50,0x14b55,0x04b60,0x0a570,0x054e4,0x0d160,
    0x0e968,0x0d520,0x0daa0,0x16aa6,0x056d0,0x04ae0,0x0a9d4,0x0a2d0,0x0d150,0x0f252,
    0x0d520
  ];

  const SOLAR_TERM_INFO = [
    0,21208,42467,63836,85337,107014,128867,150921,173149,195551,218072,240693,
    263343,285989,308563,331033,353350,375494,397447,419210,440795,462224,483532,504758
  ];
  const SOLAR_TERMS = [
    "小寒","大寒","立春","雨水","惊蛰","春分","清明","谷雨","立夏","小满","芒种","夏至",
    "小暑","大暑","立秋","处暑","白露","秋分","寒露","霜降","立冬","小雪","大雪","冬至"
  ];

  const MONTH_NAMES = ["正","二","三","四","五","六","七","八","九","十","冬","腊"];
  const DAY_NAMES = [
    "初一","初二","初三","初四","初五","初六","初七","初八","初九","初十",
    "十一","十二","十三","十四","十五","十六","十七","十八","十九","二十",
    "廿一","廿二","廿三","廿四","廿五","廿六","廿七","廿八","廿九","三十"
  ];

  // Common statutory holiday dates (假) for 2026-2028
  const HOLIDAY_DATES = new Set([
    // 2026
    "2026-01-01","2026-01-02","2026-01-03",
    "2026-02-15","2026-02-16","2026-02-17","2026-02-18","2026-02-19","2026-02-20","2026-02-21","2026-02-22","2026-02-23",
    "2026-04-04","2026-04-05","2026-04-06",
    "2026-05-01","2026-05-02","2026-05-03","2026-05-04","2026-05-05",
    "2026-06-19","2026-06-20","2026-06-21",
    "2026-09-25","2026-09-26","2026-09-27",
    "2026-10-01","2026-10-02","2026-10-03","2026-10-04","2026-10-05","2026-10-06","2026-10-07",
    // 2027
    "2027-01-01","2027-01-02","2027-01-03",
    "2027-02-05","2027-02-06","2027-02-07","2027-02-08","2027-02-09","2027-02-10","2027-02-11",
    "2027-04-03","2027-04-04","2027-04-05",
    "2027-05-01","2027-05-02","2027-05-03","2027-05-04","2027-05-05",
    "2027-06-09","2027-06-10","2027-06-11",
    "2027-09-15","2027-09-16","2027-09-17",
    "2027-10-01","2027-10-02","2027-10-03","2027-10-04","2027-10-05","2027-10-06","2027-10-07"
  ]);

  const SOLAR_FESTIVALS = {
    "01-01": "元旦",
    "05-01": "劳动节",
    "06-01": "儿童节",
    "10-01": "国庆"
  };

  const LUNAR_FESTIVALS = {
    "1-1": "春节",
    "1-15": "元宵",
    "5-5": "端午",
    "7-7": "七夕",
    "8-15": "中秋",
    "9-9": "重阳",
    "12-8": "腊八",
    "12-23": "小年"
  };

  function lYearDays(y) {
    let sum = 348;
    for (let i = 0x8000; i > 0x8; i >>= 1) {
      sum += (LUNAR_INFO[y - 1900] & i) ? 1 : 0;
    }
    return sum + leapDays(y);
  }

  function leapMonth(y) {
    return LUNAR_INFO[y - 1900] & 0xf;
  }

  function leapDays(y) {
    if (leapMonth(y)) {
      return (LUNAR_INFO[y - 1900] & 0x10000) ? 30 : 29;
    }
    return 0;
  }

  function monthDays(y, m) {
    return (LUNAR_INFO[y - 1900] & (0x10000 >> m)) ? 30 : 29;
  }

  function getSolarTerm(y, m, d) {
    const idx1 = (m - 1) * 2;
    const idx2 = idx1 + 1;
    const base = Date.UTC(1900, 0, 6, 2, 5);
    for (const idx of [idx1, idx2]) {
      const dt = new Date(base + 31556925974.7 * (y - 1900) + SOLAR_TERM_INFO[idx] * 60000);
      if (dt.getUTCMonth() + 1 === m && dt.getUTCDate() === d) {
        return SOLAR_TERMS[idx];
      }
    }
    return "";
  }

  function getLunarInfo(dateStr) {
    const [y, m, d] = dateStr.split("-").map(Number);
    const baseUtc = Date.UTC(1900, 0, 31);
    const curUtc = Date.UTC(y, m - 1, d);
    let offset = Math.round((curUtc - baseUtc) / 86400000);

    let year = 1900;
    let temp = 0;
    while (year < 2101 && offset > 0) {
      temp = lYearDays(year);
      if (offset < temp) break;
      offset -= temp;
      year++;
    }

    const leap = leapMonth(year);
    let isLeap = false;
    let month = 1;
    while (month <= 12 && offset > 0) {
      if (leap > 0 && month === leap + 1 && !isLeap) {
        --month;
        isLeap = true;
        temp = leapDays(year);
      } else {
        temp = monthDays(year, month);
      }
      if (offset < temp) break;
      offset -= temp;
      if (isLeap && month === leap) {
        isLeap = false;
      }
      month++;
    }

    const day = offset + 1;
    const mmdd = `${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const solarFest = SOLAR_FESTIVALS[mmdd] || "";
    const lunarFest = (!isLeap && LUNAR_FESTIVALS[`${month}-${day}`]) || "";
    const term = getSolarTerm(y, m, d);

    let label = "";
    let isHighlight = false;
    if (solarFest) {
      label = solarFest;
      isHighlight = true;
    } else if (lunarFest) {
      label = lunarFest;
      isHighlight = true;
    } else if (term) {
      label = term;
      isHighlight = true;
    } else if (day === 1) {
      label = `${isLeap ? "闰" : ""}${MONTH_NAMES[month - 1]}月`;
    } else {
      label = DAY_NAMES[day - 1] || "";
    }

    return {
      lunarMonth: `${isLeap ? "闰" : ""}${MONTH_NAMES[month - 1]}月`,
      lunarDay: DAY_NAMES[day - 1] || "",
      label,
      isHighlight,
      isHoliday: HOLIDAY_DATES.has(dateStr)
    };
  }

  global.LunarHelper = { getLunarInfo };
})(window);
