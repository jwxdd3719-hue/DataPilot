solve <- function(d, fallback) {
  bad <- is.na(d$ms)
  data.frame(trial = d$trial, ms = unname(ifelse(bad, fallback, d$ms)), used = unname(bad),
             stringsAsFactors = FALSE)
}
