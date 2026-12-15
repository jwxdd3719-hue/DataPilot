solve <- function(d) {
  parts <- lapply(split(seq_len(nrow(d)), d$sensor), function(i) {
    days <- sort(unique(d$day[i]))
    daily <- vapply(days, function(day) {
      v <- d$value[i][d$day[i] == day]
      v <- v[is.finite(v)]
      if (length(v)) mean(v) else NA_real_
    }, numeric(1))
    roll <- rep(NA_real_, length(days))
    if (length(days) >= 3L) {
      for (k in 3L:length(days)) {
        w <- daily[k - 2L + 0:2]
        roll[k] <- if (anyNA(w)) NA_real_ else mean(w)
      }
    }
    data.frame(sensor = d$sensor[i][1], day = days, roll3 = unname(roll), stringsAsFactors = FALSE)
  })
  if (!length(parts)) return(data.frame(sensor = character(), day = as.Date(character()),
                                        roll3 = numeric(), stringsAsFactors = FALSE))
  out <- do.call(rbind, parts)
  rownames(out) <- NULL
  out
}
