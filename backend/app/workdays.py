"""判断法定工作日。日期来自国务院办公厅每年发布的放假安排，未录入的年份按周一至周五处理。"""

from datetime import date, timedelta


def _days(start, end):
    return {start + timedelta(days=offset) for offset in range((end - start).days + 1)}


# 2027 年：国办发明电〔2026〕10 号
# https://www.gov.cn/zhengce/content/202611/content_7085101.htm
HOLIDAYS = {
    2027: _days(date(2027, 1, 1), date(2027, 1, 3))
    | _days(date(2027, 2, 5), date(2027, 2, 13))
    | _days(date(2027, 4, 3), date(2027, 4, 5))
    | _days(date(2027, 5, 1), date(2027, 5, 5))
    | {date(2027, 6, 9), date(2027, 9, 15)}
    | _days(date(2027, 10, 1), date(2027, 10, 7)),
}
WORKING_WEEKENDS = {
    2027: {
        date(2027, 1, 31),
        date(2027, 2, 14),
        date(2027, 5, 8),
        date(2027, 9, 26),
        date(2027, 10, 9),
    },
}


def is_workday(day):
    if day in WORKING_WEEKENDS.get(day.year, ()):
        return True
    return day.weekday() < 5 and day not in HOLIDAYS.get(day.year, ())


def calendar_missing(day):
    """距未录入的年份不足 30 天时返回该年份，供监控提醒。"""
    year = (day + timedelta(days=30)).year
    return year if year > 2026 and year not in HOLIDAYS else None
