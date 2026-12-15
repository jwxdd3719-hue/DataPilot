solve <- function(d) {
  keep <- !is.na(d$paid) & !is.na(d$shipped)
  ok <- d[keep, , drop = FALSE]
  data.frame(order = ok$order, days = as.numeric(ok$shipped - ok$paid), stringsAsFactors = FALSE)
}
