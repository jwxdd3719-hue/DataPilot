solve <- function(d) {
  group <- ave(d$score, d$class, FUN = function(x) mean(x, na.rm = TRUE))
  overall <- mean(d$score, na.rm = TRUE)
  data.frame(class = d$class, score = d$score, fill = ifelse(is.nan(group), overall, group),
             stringsAsFactors = FALSE)
}
