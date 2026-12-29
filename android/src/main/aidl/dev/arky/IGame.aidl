package dev.arky;
import dev.arky.IConsent;
import android.view.Surface;

interface IGame {
    int open(in Surface frames, String component, IConsent client) = 1;
    void closeScreen() = 2;
    long begin(int display, IConsent client) = 3;
    String focus(long task) = 4;
    boolean tap(long task, long frame, String window, int x, int y, long captured) = 5;
    void end(long task) = 6;
    void destroy() = 16777114;
}
