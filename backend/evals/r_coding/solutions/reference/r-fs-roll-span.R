solve <- function(d) {
  n <- nrow(d)
  w4 <- rep(NA_real_, n)
  if (n >= 4L) {
    for (k in 4L:n) if (d$week[k] - d$week[k - 3L] <= 3) w4[k] <- sum(d$cases[(k - 3L):k])
  }
  data.frame(week = d$week, cases = d$cases, w4 = w4, stringsAsFactors = FALSE)
}
