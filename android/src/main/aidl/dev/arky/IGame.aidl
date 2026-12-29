package dev.arky;

import dev.arky.IConsent;

interface IGame {
    String focus(int display) = 1;
    boolean tap(int display, String window, int x, int y, long captured, IConsent consent) = 2;
    void destroy() = 16777114;
}
