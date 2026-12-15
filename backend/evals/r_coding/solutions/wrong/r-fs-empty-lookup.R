solve <- function(d, m) {
  ok <- merge(d, m, by = "item", all = FALSE)
  data.frame(item = ok$item, region = ok$region, price = ok$price, stringsAsFactors = FALSE)
}
