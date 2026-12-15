solve <- function(d) {
  days <- sort(unique(d$day))
  daily <- vapply(days, function(day) max(d$temp[d$day == day]), numeric(1))
  names(daily) <- as.character(days)
  high <- vapply(days, function(day) {
    hit <- names(daily) %in% as.character(seq(day - 2, day, by = 1))
    if (sum(hit) == 3L) max(daily[hit]) else NA_real_
  }, numeric(1))
  out <- data.frame(day = days, high3 = unname(high), stringsAsFactors = FALSE)
  out[!is.na(out$high3), , drop = FALSE]
}
