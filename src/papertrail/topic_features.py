"""Shared lexical features for the topic worker and offline comparisons."""

CUSTOM_STOPWORDS = [
    "paper",
    "papers",
    "propose",
    "proposed",
    "proposes",
    "method",
    "methods",
    "approach",
    "approaches",
    "results",
    "result",
    "using",
    "based",
    "study",
    "studies",
    "show",
    "shows",
    "shown",
    "present",
    "presents",
    "presented",
    "however",
    "also",
    "can",
    "may",
    "new",
    "novel",
    "via",
    "et",
    "al",
]


def lexical_words(raw):
    """Return documents with at least three distinct non-stopword terms."""
    from pyspark.sql import functions as F
    from pyspark.ml.feature import RegexTokenizer, StopWordsRemover
    weighted = raw.withColumn(
        "text",
        F.concat_ws(
            " ", F.col("title"), F.col("title"), F.coalesce("abstract", F.lit(""))
        ),
    )
    tokens = RegexTokenizer(
        inputCol="text",
        outputCol="tokens",
        pattern=r"[^\p{L}\p{Nd}]+",
        minTokenLength=3,
        toLowercase=True,
    ).transform(weighted)
    stopwords = StopWordsRemover.loadDefaultStopWords("english") + CUSTOM_STOPWORDS
    words = StopWordsRemover(
        inputCol="tokens",
        outputCol="words",
        stopWords=list(dict.fromkeys(stopwords)),
    ).transform(tokens)
    # 标题重复加权不应把只有一个词的论文误记为具有足够语义证据。
    usable = words.where(F.size(F.array_distinct("words")) >= 3)
    return usable, stopwords


def add_phrases(usable, stopwords):
    """Preserve field boundaries when adding adjacent phrases."""
    from pyspark.sql import functions as F
    from pyspark.ml.feature import RegexTokenizer
    from pyspark.ml.feature import NGram

    # Generate adjacency on each original field before stop-word removal.
    # Spark expressions keep this step inside the distributed JVM pipeline.
    tokenizer = RegexTokenizer(
        inputCol="phrase_text",
        outputCol="phrase_tokens",
        pattern=r"[^\p{L}\p{Nd}]+",
        minTokenLength=1,
    )
    ngram = NGram(n=2, inputCol="phrase_tokens", outputCol="phrase_pairs")

    def useful_phrase(pair):
        first = F.element_at(F.split(pair, " "), 1)
        second = F.element_at(F.split(pair, " "), 2)
        return (
            (F.length(first) >= 3)
            & (F.length(second) >= 3)
            & ~first.isin(stopwords)
            & ~second.isin(stopwords)
        )

    for field in ("title", "abstract"):
        terms = tokenizer.transform(
            usable.withColumn(
                "phrase_text", F.coalesce(F.col(field), F.lit(""))
            )
        )
        usable = (
            ngram.transform(terms)
            .withColumn(
                "words",
                F.concat("words", F.filter("phrase_pairs", useful_phrase)),
            )
            .drop("phrase_text", "phrase_tokens", "phrase_pairs")
        )
    return usable
