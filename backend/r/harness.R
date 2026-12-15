#!/usr/bin/env Rscript
# DataPilot R 执行包装器（开发文档 §7.2）
#
# 用法：Rscript --vanilla harness.R <execution_dir> <timeout_seconds>
#
# 职责：
#   1. 读 input_manifest.json，把每个 parquet 加载为同名 data.frame
#   2. source("user_script.R", echo=TRUE)（echo 输出进 run.log 便于定位）
#   3. 契约校验：outputs/result.json 必须存在且可解析（附录 B 结构）
#   4. 错误捕获：parse() 语法检查给精确行号；run.error 用 tryCatch 捕获
#   5. 正常退出码 0，失败非 0；stdout/stderr 由调用方重定向到 run.log

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 1) {
  cat("usage: harness.R <execution_dir> [timeout_seconds]\n", file = stderr())
  quit(status = 2)
}
exec_dir <- normalizePath(args[[1]], mustWork = TRUE)

write_error <- function(message, line = NULL, stage = "r_exec") {
  # 错误报告写到 outputs/error.json（由后端解析进 executions.error）。
  # 注意：Windows 下 write_json 默认 native encoding 会产生乱码，必须显式 UTF-8。
  err <- list(stage = stage, message = message, line = line, stderr_tail = NULL)
  out_dir <- file.path(exec_dir, "outputs")
  dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)
  con <- file(file.path(out_dir, "error.json"), open = "wb")
  on.exit(close(con))
  writeLines(jsonlite::toJSON(err, auto_unbox = TRUE), con = con, useBytes = TRUE)
  cat(sprintf("[harness] ERROR %s (line: %s)\n", message, ifelse(is.null(line), "NA", line)),
      file = stderr())
  quit(status = 1)
}

main <- function() {
  exec_dir <- exec_dir  # 局部化（避免 R 的惰性求值把闭包环境搞混）
  setwd(exec_dir)  # 用户脚本的相对路径（outputs/、ggsave PNG）一律基于 exec_dir
  out_dir <- file.path(exec_dir, "outputs")
  dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

  # 运行时错误行号提取：错误对象的 call 可能带 srcref
  .get_error_line <- function(e) {
    calls <- sys.calls()
    for (cl in rev(calls)) {
      sr <- attr(cl, "srcref")
      if (!is.null(sr) && length(sr) > 0 && !is.null(sr[[1]])) {
        return(as.integer(sr[[1]])[[1]])
      }
    }
    NULL
  }
  environment(.get_error_line) <- environment()

  # ---- 1. 输入注入（input_manifest.json → data.frame）----
  manifest_path <- file.path(exec_dir, "input_manifest.json")
  if (file.exists(manifest_path)) {
    manifest <- jsonlite::fromJSON(manifest_path, simplifyVector = FALSE)
    for (item in manifest$inputs) {
      logical_name <- item$logical_name
      parquet <- item$parquet
      if (!file.exists(parquet)) {
        write_error(sprintf("输入文件不存在：%s", parquet), stage = "input")
      }
      assign(logical_name, arrow::read_parquet(parquet), envir = .GlobalEnv)
      cat(sprintf("[harness] loaded input '%s' (%d rows)\n", logical_name, nrow(get(logical_name))))
    }
  } else {
    cat("[harness] no input manifest — running without data\n")
  }

  user_script <- file.path(exec_dir, "user_script.R")

  # ---- 2. 语法预检（精确行号，AC-22）----
  exprs <- tryCatch(
    parse(file = user_script, keep.source = TRUE),
    error = function(e) {
      # parse 错误消息形如 "object ... <text>:3:5: unexpected ..."
      line <- NULL
      m <- regmatches(e$message, regexpr(":[0-9]+:[0-9]+:", e$message))
      if (length(m) > 0) line <- as.integer(strsplit(substr(m, 2, nchar(m) - 1), ":")[[1]][[1]])
      write_error(sprintf("语法错误：%s", sub("^<text>:", "", e$message)), line = line, stage = "parse")
    }
  )

  # ---- 3. 执行（tryCatch 捕获运行时错误；source echo 输出进 run.log 便于定位）----
  tryCatch(
    {
      source(user_script, local = .GlobalEnv, echo = TRUE, keep.source = TRUE, max.deparse.length = 200)
    },
    error = function(e) {
      # 运行时错误：尽力从 srcref 找 user_script 行号
      line <- .get_error_line(e)
      write_error(sprintf("运行时错误：%s", conditionMessage(e)), line = line, stage = "runtime")
    }
  )

  # ---- 4. 契约校验（result.json 存在 + 可解析 + 附录 B 必填字段，§附录 B）----
  result_path <- file.path(out_dir, "result.json")
  if (!file.exists(result_path)) {
    write_error(
      paste0(
        "R 脚本必须将结果写入 outputs/result.json（含 method/inputs/statistics/",
        "diagnostics/narrative/charts 字段），未找到该文件"
      ),
      stage = "contract"
    )
  }
  result <- tryCatch(
    jsonlite::fromJSON(result_path, simplifyVector = FALSE),
    error = function(e) write_error(sprintf("outputs/result.json 不是合法 JSON：%s", e$message), stage = "contract")
  )
  required <- c("method", "statistics", "diagnostics", "narrative", "charts")
  missing <- required[!required %in% names(result)]
  if (length(missing) > 0) {
    write_error(
      sprintf("outputs/result.json 缺少必填字段：%s（见契约附录 B）", paste(missing, collapse = ", ")),
      stage = "contract"
    )
  }

  # ---- 5. 图表文件存在性校验 ----
  for (chart in unlist(result$charts)) {
    if (!file.exists(file.path(out_dir, chart))) {
      write_error(sprintf("result.json 声明的图表不存在：outputs/%s", chart), stage = "contract")
    }
  }

  cat("[harness] OK — result.json valid\n")
  quit(status = 0)
}

main()
