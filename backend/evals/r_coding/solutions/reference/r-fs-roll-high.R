solve <- function(d) {
  days <- sort(unique(d$day))
  daily <- vapply(days, function(day) max(d$temp[d$day == day]), numeric(1))
  n <- length(days)
  if (n < 3L) return(data.frame(day = as.Date(character()), high3 = numeric(), stringsAsFactors = FALSE))
  high <- vapply(3L:n, function(k) max(daily[k - 2L + 0:2]), numeric(1))
  data.frame(day = days[3L:n], high3 = unname(high), stringsAsFactors = FALSE)
}
