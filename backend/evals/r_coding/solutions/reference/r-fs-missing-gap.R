solve <- function(d) {
  keep <- !is.na(d$paid) & !is.na(d$shipped)
  ok <- d[keep, , drop = FALSE]
  days <- as.integer(ok$shipped - ok$paid)
  out <- data.frame(order = ok$order, days = days, stringsAsFactors = FALSE)[order(days, ok$order), , drop = FALSE]
  rownames(out) <- NULL
  out
}
