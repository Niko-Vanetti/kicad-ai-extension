/* La clase String de Arduino, con lo que se usa a diario. */
#ifndef KSIM_WSTRING_H
#define KSIM_WSTRING_H
#include <string>
#include <cstdlib>
#include <cstdio>
#include <cctype>
class String {
public:
    String(const char *s = "") : s_(s ? s : "") {}
    String(const std::string &s) : s_(s) {}
    explicit String(char c) : s_(1, c) {}
    explicit String(int v, int base = 10) : s_(num((long)v, base)) {}
    explicit String(unsigned v, int base = 10) : s_(unum(v, base)) {}
    explicit String(long v, int base = 10) : s_(num(v, base)) {}
    explicit String(unsigned long v, int base = 10) : s_(unum(v, base)) {}
    explicit String(double v, int digits = 2) { char b[64]; snprintf(b, sizeof b, "%.*f", digits, v); s_ = b; }
    const char *c_str() const { return s_.c_str(); }
    unsigned length() const { return (unsigned)s_.size(); }
    bool isEmpty() const { return s_.empty(); }
    char charAt(unsigned i) const { return i < s_.size() ? s_[i] : 0; }
    char operator[](unsigned i) const { return charAt(i); }
    void setCharAt(unsigned i, char c) { if (i < s_.size()) s_[i] = c; }
    bool reserve(unsigned n) { s_.reserve(n); return true; }
    String &operator+=(const String &o) { s_ += o.s_; return *this; }
    String &operator+=(const char *o) { if (o) s_ += o; return *this; }
    String &operator+=(char c) { s_ += c; return *this; }
    template <class T> String &operator+=(T v) { return *this += String(v); }
    template <class T> bool concat(T v) { *this += v; return true; }
    bool operator==(const String &o) const { return s_ == o.s_; }
    bool operator!=(const String &o) const { return s_ != o.s_; }
    bool operator==(const char *o) const { return s_ == (o ? o : ""); }
    bool operator!=(const char *o) const { return !(*this == o); }
    bool operator<(const String &o) const { return s_ < o.s_; }
    bool equals(const String &o) const { return s_ == o.s_; }
    bool equalsIgnoreCase(const String &o) const { String a = *this, b = o; a.toLowerCase(); b.toLowerCase(); return a == b; }
    bool startsWith(const String &o) const { return s_.compare(0, o.s_.size(), o.s_) == 0; }
    bool endsWith(const String &o) const { return s_.size() >= o.s_.size() && s_.compare(s_.size() - o.s_.size(), o.s_.size(), o.s_) == 0; }
    int indexOf(char c, unsigned from = 0) const { return at(s_.find(c, from)); }
    int indexOf(const String &o, unsigned from = 0) const { return at(s_.find(o.s_, from)); }
    int lastIndexOf(char c) const { return at(s_.rfind(c)); }
    String substring(unsigned a) const { return a < s_.size() ? String(s_.substr(a)) : String(); }
    String substring(unsigned a, unsigned b) const { return a < s_.size() && b > a ? String(s_.substr(a, b - a)) : String(); }
    void replace(const String &a, const String &b) {
        if (a.s_.empty()) return;
        for (size_t p = 0; (p = s_.find(a.s_, p)) != std::string::npos; p += b.s_.size()) s_.replace(p, a.s_.size(), b.s_);
    }
    void remove(unsigned i, unsigned n = ~0u) { if (i < s_.size()) s_.erase(i, n); }
    void toLowerCase() { for (char &c : s_) c = (char)tolower((unsigned char)c); }
    void toUpperCase() { for (char &c : s_) c = (char)toupper((unsigned char)c); }
    void trim() {
        while (!s_.empty() && isspace((unsigned char)s_.back())) s_.pop_back();
        while (!s_.empty() && isspace((unsigned char)s_.front())) s_.erase(0, 1);
    }
    long toInt() const { return atol(s_.c_str()); }
    float toFloat() const { return (float)atof(s_.c_str()); }
    double toDouble() const { return atof(s_.c_str()); }
private:
    static int at(size_t p) { return p == std::string::npos ? -1 : (int)p; }
    static std::string unum(unsigned long v, int base) {
        std::string r;
        do { int d = (int)(v % (unsigned)base); r.insert(r.begin(), (char)(d < 10 ? '0' + d : 'a' + d - 10)); v /= (unsigned)base; } while (v);
        return r;
    }
    static std::string num(long v, int base) { return v < 0 ? "-" + unum((unsigned long)-v, base) : unum((unsigned long)v, base); }
    std::string s_;
};
inline String operator+(String a, const String &b) { a += b; return a; }
inline String operator+(String a, const char *b) { a += b; return a; }
inline String operator+(const char *a, const String &b) { return String(a) + b; }
inline String operator+(String a, char b) { a += b; return a; }
inline String operator+(String a, int b) { a += b; return a; }
inline String operator+(String a, unsigned b) { a += b; return a; }
inline String operator+(String a, long b) { a += b; return a; }
inline String operator+(String a, unsigned long b) { a += b; return a; }
inline String operator+(String a, double b) { a += b; return a; }
#endif
