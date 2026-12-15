solve <- function(d) {
  o <- order(d$sensor, d$day)
  d <- d[o, , drop = FALSE]
  roll <- rep(NA_real_, nrow(d))
  if (nrow(d) >= 3L) {
    for (k in 3L:nrow(d)) {
      w <- d$value[k - 2L + 0:2]
      roll[k] <- if (anyNA(w)) NA_real_ else mean(w)
    }
  }
  data.frame(sensor = d$sensor, day = d$day, roll3 = roll, stringsAsFactors = FALSE)
}
