# DataPilot R coding judge. Frozen 2026-11-22 for the r-few-shot-ab batch; driver: scripts/evalhub_r_judge.py.
# Amended 2026-11-23: `inherits` reviewed (base class predicate, no I/O) and whitelisted; both --self-check and --archive-check re-run after this edit.
# Interface kept as-is: Rscript --vanilla judge.R <fixtures> <fixtures> <candidate> <case id>;
# stdout is exactly three TEST lines, or one INVALID / REVIEW / SAFE line.
# The zero-length-column exemption and the r-new- / r-latest task names are copied verbatim from the
# 2026-11-18 batch so archived verdicts stay reproducible; new fixtures carry empty-result column types
# in the third `types` field instead of changing that exemption.
args <- commandArgs(trailingOnly = TRUE)
source(args[1], encoding='UTF-8')
source(args[2], encoding='UTF-8')
run <- function(file, task) {
  text <- readLines(file, encoding='UTF-8', warn=FALSE)
  parsed <- tryCatch(parse(text=text, encoding='UTF-8'), error=function(e) e)
  if (inherits(parsed,'error')) {
    cat('INVALID',conditionMessage(parsed),sep='\t'); return(invisible(NULL))
  }
  # Only evaluate a solve definition whose calls are known data operations.
  # Fixtures supply plain vectors/data.frames, not externally controlled objects.
  allowed <- strsplit(paste(
    '{ ( [ [[ $ <- = if for while break next return function + - * / ^ : %% %/% %in% %>%',
    '== != < <= > >= & && | || ! ~ |>',
    'data.frame as.data.frame tibble as_tibble nrow ncol NROW NCOL length lengths seq seq.Date seq_len seq_along seq.int',
    'numeric double integer character logical vector rep rep.int rep_len c cbind rbind list unlist matrix',
    'as.numeric as.double as.integer as.character as.Date as.logical is.Date is.null is.na is.nan is.finite is.infinite anyNA missing is.factor',
    'isTRUE isFALSE is.data.frame is.numeric is.character is.logical identical inherits stop stopifnot warning',
    'unique duplicated sort order rank which which.min which.max match names rownames row.names setNames unname nzchar',
    'split split.default unsplit expand.grid merge aggregate ave table xtabs tabulate cut with within transform subset',
    'all any sum prod max min pmax pmin mean median sd var range cumsum cummax diff round abs floor ceiling sqrt',
    'lm lm.fit coef cov complete.cases na.omit na.exclude na.pass filter ts difftime format paste paste0 sprintf',
    'ifelse if_else replace factor levels drop droplevels rowSums colSums rowsum head tail rev is.unsorted',
    'lapply sapply vapply mapply Map Reduce Filter Negate apply tapply do.call',
    'summarise summarize mutate group_by group_modify group_split ungroup arrange select rename transmute count',
    'left_join inner_join right_join full_join distinct bind_rows case_when n n_distinct coalesce slice',
    'slice_head slice_tail slice_max pivot_longer pivot_wider complete replace_na all_of any_of across lag lead pick',
    'nchar trimws tolower toupper gsub sub grepl strsplit strtoi setdiff intersect union append anyDuplicated I as.vector pull first last between',
    'length<- names<- rownames<- row.names<- class<- levels<-'), ' +')[[1]]
  rec <- function(head, name) is.call(head) && identical(head[[1]],as.name(name))
  if (length(parsed)!=1L || !rec(parsed[[1]],'<-') || !identical(parsed[[1]][[2]],as.name('solve')) || !rec(parsed[[1]][[3]],'function')) {
    cat('INVALID','Expected one solve <- function definition',sep='\t'); return(invisible(NULL))
  }
  local_calls <- character()
  scan_defs <- function(node) {
    if (is.call(node) && length(node)==3L && rec(node,'<-') && is.symbol(node[[2]]) && rec(node[[3]],'function'))
      local_calls <<- c(local_calls, as.character(node[[2]]))
    if (is.call(node) || is.expression(node) || is.pairlist(node))
      for (i in seq_along(node)) if (!identical(node[[i]],quote(expr=))) scan_defs(node[[i]])
  }
  scan_defs(parsed)
  allowed <- c(allowed,local_calls)
  unknown <- character()
  scan_calls <- function(node) {
    if (is.expression(node) || is.pairlist(node))
      for (i in seq_along(node)) if (!identical(node[[i]],quote(expr=))) scan_calls(node[[i]])
    if (!is.call(node)) return(invisible(NULL))
    head <- node[[1]]
    if (is.symbol(head)) {
      name <- as.character(head)
      if (name=='::' && length(node)==3L && is.symbol(node[[2]]) && is.symbol(node[[3]]) &&
          as.character(node[[2]]) %in% c('base','stats','dplyr','tidyr','tibble','utils') && as.character(node[[3]]) %in% allowed) return(invisible(NULL))
      if (!name %in% allowed) unknown <<- c(unknown,name)
      if (name=='do.call') {
        target <- node[[2]]
        if ((!is.character(target) && !is.symbol(target)) || !as.character(target) %in% c('rbind','cbind','data.frame'))
          unknown <<- c(unknown,'dynamic do.call')
      }
    } else if (!rec(head,'::')) unknown <<- c(unknown,'dynamic call')
    for (i in seq_along(node)) if (!identical(node[[i]],quote(expr=))) scan_calls(node[[i]])
  }
  scan_calls(parsed)
  if (length(unknown)) {
    cat('REVIEW',paste(unique(unknown),collapse=', '),sep='\t'); return(invisible(NULL))
  }
  if (Sys.getenv('DATAPILOT_SCAN_ONLY')=='1') {
    cat('SAFE',sep='\t'); return(invisible(NULL))
  }
  candidate <- new.env(parent=globalenv())
  eval(parsed,envir=candidate)
  for (i in seq_along(fixture[[task]])) {
    current <- fixture[[task]][[i]]
    result <- tryCatch({
      actual <- do.call(candidate$solve,current$args)
      expected <- current$expected
      if (!is.data.frame(actual)) stop('result must inherit data.frame')
      if (!identical(names(actual),names(expected))) stop('column names/order differ')
      if (nrow(actual)!=nrow(expected)) stop(sprintf('row count: actual %d, expected %d',nrow(actual),nrow(expected)))
      for (column in names(expected)) {
        a <- actual[[column]]; e <- expected[[column]]
        # Zero-length columns skip the per-column comparison below: that exemption is copied verbatim
        # from the 2026-11-18 batch so the old numbers stay comparable. Empty-table column types are
        # this batch's test point, so fixtures declare them with `types` (old fixtures do not, so
        # their verdicts are unchanged).
        if (!length(e) && !startsWith(task,'r-new-') && task!='r-latest') next
        if (inherits(a,'Date') != inherits(e,'Date')) stop(sprintf('%s Date type differs',column))
        if (is.character(e) && !is.character(a)) stop(sprintf('%s must be character',column))
        if (is.numeric(e) && !is.numeric(a)) stop(sprintf('%s must be numeric',column))
        if (is.logical(e) && !all(is.na(e)) && !is.logical(a)) stop(sprintf('%s must be logical',column))
        if (column=='review' && !is.logical(a)) stop('review must be logical even on zero rows')
        if (is.numeric(e) && !identical(is.nan(e),is.nan(a))) stop(sprintf('%s NaN mask differs',column))
        same <- all.equal(unname(a),unname(e),tolerance=1e-8,check.attributes=inherits(e,'Date'))
        if (!isTRUE(same)) stop(sprintf('%s: %s (actual %s / expected %s)',column,paste(same,collapse=' '),paste(a,collapse=','),paste(e,collapse=',')))
      }
      for (column in names(current$types)) {
        a <- actual[[column]]; want <- current$types[[column]]
        if (identical(want,'Date')) {
          if (!inherits(a,'Date')) stop(sprintf('%s must stay Date',column))
        } else if (!identical(storage.mode(a),want)) {
          stop(sprintf('%s storage mode %s, expected %s',column,storage.mode(a),want))
        }
      }
      'PASS\tmatched'
    },error=function(e) paste('FAIL',conditionMessage(e),sep='\t'))
    cat('TEST',i,gsub('[\r\n]',' ',result),sep='\t'); cat('\n')
  }
}
run(args[3],args[4])
