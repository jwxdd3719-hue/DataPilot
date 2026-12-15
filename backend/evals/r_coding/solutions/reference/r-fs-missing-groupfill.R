solve <- function(d) {
  ok <- is.finite(d$score)
  overall <- if (any(ok)) mean(d$score[ok]) else NA_real_
  group <- tapply(d$score, d$class, function(x) {
    v <- x[is.finite(x)]
    if (length(v)) mean(v) else NA_real_
  })
  own <- unname(group[d$class])
  data.frame(class = d$class, score = d$score, fill = ifelse(is.na(own), overall, own),
             stringsAsFactors = FALSE)
}
