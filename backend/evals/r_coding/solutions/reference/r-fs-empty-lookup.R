solve <- function(d, m) {
  pos <- match(d$item, m$item)
  hit <- which(!is.na(pos))
  region <- rep("unknown", nrow(d))
  region[hit] <- m$region[pos[hit]]
  data.frame(item = d$item, region = region, price = d$price, stringsAsFactors = FALSE)
}
