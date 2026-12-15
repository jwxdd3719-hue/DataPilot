solve <- function(d) {
  keep <- !is.na(d$note) & d$note != ""
  data.frame(id = d$id[keep], note = d$note[keep], width = nchar(d$note[keep]), stringsAsFactors = FALSE)
}
