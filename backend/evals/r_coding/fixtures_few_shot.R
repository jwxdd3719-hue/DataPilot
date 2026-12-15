# Nine tasks authored 2026-11-22 for r-few-shot-ab (empty table / missing values / rolling window),
# hand-computed expectations. Sourced after fixtures_archived.R, which is where `d` and `frame` come from.
# Fixtures for the 9 new R questions in the V1.5.1 few-shot A/B (3 tests each).
# Keep this file ASCII-only: source(encoding='UTF-8') still misreads multi-byte comments
# under R's Windows native locale, which is why the 2026-11-18 fixture files are English too.
# Each question covers: normal multi-group input, a missing/non-finite boundary, and a degenerate
# empty-table or too-short-window result.
# `types` asserts column storage modes that the per-column loop skips on zero rows: that skip is the
# archived 2026-11-18 exemption, kept verbatim so the old batch stays comparable, while "types must
# survive an empty result" is exactly what this batch is testing.
test <- function(args, expected, types = NULL) list(args = args, expected = expected, types = types)
empty_date <- as.Date(character())

fixture <- c(fixture, list(
  `r-fs-empty-note` = list(
    test(list(frame(id = c(1, 2, 3, 4, 5), note = c(' a  ', NA, '', '\t', 'abcdef'))),
         frame(id = c(1, 5), note = c('a', 'abcdef'), width = c(1L, 6L))),
    test(list(frame(id = c(7, 8, 9), note = c('\t x y ', '   ', ' z'))),
         frame(id = c(7, 9), note = c('x y', 'z'), width = c(3L, 1L))),
    test(list(frame(id = numeric(), note = character())),
         frame(id = numeric(), note = character(), width = integer()),
         types = list(id = 'double', note = 'character', width = 'integer'))),

  `r-fs-empty-sides` = list(
    test(list(frame(pair = c('b', 'a', 'b', 'c', 'a'), side = c('Right', 'left', NA, 'Left', 'right'))),
         frame(pair = c('a', 'b', 'c'), n_sides = c(2L, 2L, 1L), has_left = c(TRUE, FALSE, FALSE))),
    test(list(frame(pair = c('x', 'x', 'x'), side = c(NA_character_, 'LEFT', NA_character_))),
         frame(pair = 'x', n_sides = 3L, has_left = FALSE)),
    test(list(frame(pair = character(), side = character())),
         frame(pair = character(), n_sides = integer(), has_left = logical()),
         types = list(pair = 'character', n_sides = 'integer', has_left = 'logical'))),

  `r-fs-empty-lookup` = list(
    test(list(frame(item = c('a', 'b', 'a', 'c'), price = c(10, NA, 7, 5)),
              frame(item = c('a', 'c'), region = c('north', 'south'))),
         frame(item = c('a', 'b', 'a', 'c'), region = c('north', 'unknown', 'north', 'south'),
               price = c(10, NA, 7, 5))),
    test(list(frame(item = c('z', NA_character_), price = c(1, 2)),
              frame(item = character(), region = character())),
         frame(item = c('z', NA_character_), region = c('unknown', 'unknown'), price = c(1, 2))),
    test(list(frame(item = character(), price = numeric()), frame(item = 'a', region = 'north')),
         frame(item = character(), region = character(), price = numeric()),
         types = list(item = 'character', region = 'character', price = 'double'))),

  `r-fs-missing-groupfill` = list(
    test(list(frame(class = c('a', 'b', 'a', 'b', 'c'), score = c(2, 100, 4, NA, NA))),
         frame(class = c('a', 'b', 'a', 'b', 'c'), score = c(2, 100, 4, NA, NA),
               fill = c(3, 100, 3, 100, 106 / 3))),
    test(list(frame(class = c('x', 'y', 'x'), score = c(NA_real_, NaN, -Inf))),
         frame(class = c('x', 'y', 'x'), score = c(NA_real_, NaN, -Inf),
               fill = c(NA_real_, NA_real_, NA_real_))),
    test(list(frame(class = c('a', 'z', 'a', 'z'), score = c(NA, Inf, 6, -Inf))),
         frame(class = c('a', 'z', 'a', 'z'), score = c(NA, Inf, 6, -Inf), fill = c(6, 6, 6, 6)))),

  `r-fs-missing-fallback` = list(
    test(list(frame(trial = c('a', 'b', 'c', 'd'), ms = c(1.5, NA, NaN, Inf)), 9),
         frame(trial = c('a', 'b', 'c', 'd'), ms = c(1.5, 9, 9, 9), used = c(FALSE, TRUE, TRUE, TRUE))),
    test(list(frame(trial = c('p', 'q'), ms = c(0, -3)), 0),
         frame(trial = c('p', 'q'), ms = c(0, -3), used = c(FALSE, FALSE))),
    test(list(frame(trial = character(), ms = numeric()), 7),
         frame(trial = character(), ms = numeric(), used = logical()),
         types = list(trial = 'character', ms = 'double', used = 'logical'))),

  `r-fs-missing-gap` = list(
    test(list(frame(order = c('d', 'a', 'b', 'c'), paid = d(c('2024-06-01', '2024-03-05', '2024-01-01', '2024-02-10')), shipped = d(c('2024-06-11', '2024-03-01', '2024-01-05', NA)))),
         frame(order = c('a', 'b', 'd'), days = c(-4L, 4L, 10L))),
    test(list(frame(order = c('z', 'y', 'x'), paid = d(rep('2024-01-01', 3)), shipped = d(rep('2024-01-04', 3)))),
         frame(order = c('x', 'y', 'z'), days = c(3L, 3L, 3L))),
    test(list(frame(order = c('a', 'b'), paid = d(c('2024-01-01', NA)), shipped = d(c(NA, '2024-01-02')))),
         frame(order = character(), days = integer()),
         types = list(order = 'character', days = 'integer'))),

  `r-fs-roll-sensor` = list(
    test(list(frame(sensor = c('a', 'a', 'a', 'a', 'b'),
                    day = d(c('2024-01-03', '2024-01-01', '2024-01-02', '2024-01-02', '2024-01-01')),
                    value = c(3, 1, 5, 7, 2))),
         frame(sensor = c('a', 'a', 'a', 'b'),
               day = d(c('2024-01-01', '2024-01-02', '2024-01-03', '2024-01-01')),
               roll3 = c(NA_real_, NA_real_, 10 / 3, NA_real_))),
    test(list(frame(sensor = c('c', 'c', 'c'), day = d(c('2024-02-01', '2024-02-02', '2024-02-03')),
                    value = c(4, NA, 8))),
         frame(sensor = c('c', 'c', 'c'), day = d(c('2024-02-01', '2024-02-02', '2024-02-03')),
               roll3 = c(NA_real_, NA_real_, NA_real_))),
    test(list(frame(sensor = c('s', 's', 's', 's'),
                    day = d(c('2024-05-01', '2024-05-02', '2024-05-04', '2024-05-05')),
                    value = c(2, 4, 6, 8))),
         frame(sensor = c('s', 's', 's', 's'),
               day = d(c('2024-05-01', '2024-05-02', '2024-05-04', '2024-05-05')),
               roll3 = c(NA_real_, NA_real_, 4, 6)))),

  `r-fs-roll-span` = list(
    test(list(frame(week = c(1L, 2L, 3L, 4L, 5L, 6L), cases = c(1, 2, 3, 4, 5, 6))),
         frame(week = c(1L, 2L, 3L, 4L, 5L, 6L), cases = c(1, 2, 3, 4, 5, 6),
               w4 = c(NA_real_, NA_real_, NA_real_, 10, 14, 18))),
    test(list(frame(week = c(1L, 2L, 3L, 7L, 8L, 9L, 10L), cases = c(1, 1, 1, 10, 20, 30, 40))),
         frame(week = c(1L, 2L, 3L, 7L, 8L, 9L, 10L), cases = c(1, 1, 1, 10, 20, 30, 40),
               w4 = c(NA_real_, NA_real_, NA_real_, NA_real_, NA_real_, NA_real_, 100))),
    test(list(frame(week = c(1L, 2L, 3L, 5L, 6L, 7L), cases = c(1, 2, 3, 4, 5, 6))),
         frame(week = c(1L, 2L, 3L, 5L, 6L, 7L), cases = c(1, 2, 3, 4, 5, 6),
               w4 = c(NA_real_, NA_real_, NA_real_, NA_real_, NA_real_, NA_real_)))),

  `r-fs-roll-high` = list(
    test(list(frame(day = d(c('2024-04-01', '2024-04-03', '2024-04-02', '2024-04-04', '2024-04-02')),
                    temp = c(1, 5, 3, 2, 4))),
         frame(day = d(c('2024-04-03', '2024-04-04')), high3 = c(5, 5))),
    test(list(frame(day = d(c('2024-04-10', '2024-04-02', '2024-04-06')), temp = c(7, 1, 4))),
         frame(day = d('2024-04-10'), high3 = 7)),
    test(list(frame(day = empty_date, temp = numeric())),
         frame(day = empty_date, high3 = numeric()),
         types = list(day = 'Date', high3 = 'double')))))
