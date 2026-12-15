solve <- function(d, fallback) {
  used <- !is.finite(d$ms)
  ms <- d$ms
  ms[used] <- fallback
  data.frame(trial = d$trial, ms = ms, used = used, stringsAsFactors = FALSE)
}
