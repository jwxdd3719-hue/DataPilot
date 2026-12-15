solve <- function(d) {
  keys <- sort(unique(d$pair))
  left <- !is.na(d$side) & d$side == "left"
  data.frame(pair = keys,
             n_sides = unname(vapply(keys, function(k) sum(d$pair == k), integer(1))),
             has_left = unname(vapply(keys, function(k) any(left[d$pair == k]), logical(1))),
             stringsAsFactors = FALSE)
}
