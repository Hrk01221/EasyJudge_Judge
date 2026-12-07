#include <bits/stdc++.h>
int main() {
    std::vector<int> v(100'000'000, 1);  // ~400 MB, touched
    long long s = 0; for (int x : v) s += x;
    std::cout << s << "\n";
}
