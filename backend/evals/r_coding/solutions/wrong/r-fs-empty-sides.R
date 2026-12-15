solve <- function(d) {
  keys <- sort(unique(d$pair))
  data.frame(pair = keys,
             n_sides = unname(vapply(keys, function(k) sum(d$pair == k), integer(1))),
             has_left = unname(vapply(keys, function(k) any(d$side[d$pair == k] %in% c("left", "Left")), logical(1))),
             stringsAsFactors = FALSE)
}
