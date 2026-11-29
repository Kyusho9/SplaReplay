#import <Cocoa/Cocoa.h>
#include <Python.h>
#include <stdio.h>
#include <unistd.h>

static int showError(NSString *message) {
    fprintf(stderr, "%s\n", message.UTF8String);
    [NSApplication sharedApplication];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"SplaReplay 无法启动";
    alert.informativeText = message;
    [alert runModal];
    return 1;
}

int main(void) {
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *resources = bundle.resourcePath;
        NSString *python = [resources stringByAppendingPathComponent:@"python/bin/python3.12"];
        NSString *support = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/SplaReplay"];
        NSString *version = [bundle objectForInfoDictionaryKey:@"SplaReplaySeedVersion"];
        NSString *runtime = [[support stringByAppendingPathComponent:@"Runtime"] stringByAppendingPathComponent:version];
        NSString *interpreter = [runtime stringByAppendingPathComponent:@"bin/python3.12"];
        NSTask *prepare = [[NSTask alloc] init];
        prepare.executableURL = [NSURL fileURLWithPath:python];
        prepare.arguments = @[@"-IB", [resources stringByAppendingPathComponent:@"prepare.py"], runtime];
        NSError *error = nil;
        if (![prepare launchAndReturnError:&error]) return showError(error.localizedDescription);
        [prepare waitUntilExit];
        if (prepare.terminationStatus != 0)
            return showError(@"无法准备运行环境。请确认用户资料库可写、磁盘空间充足，然后重试。");

        NSString *config = [support stringByAppendingPathComponent:@"config/local.json"];
        NSString *oldConfig = [NSHomeDirectory() stringByAppendingPathComponent:@"SplaReplay/config/local.json"];
        NSFileManager *files = NSFileManager.defaultManager;
        if (![files fileExistsAtPath:config] && [files fileExistsAtPath:oldConfig]) config = oldConfig;
        if (chdir(support.fileSystemRepresentation) != 0) return showError(@"无法打开应用数据目录。");

        // Keep the Cocoa bundle as the GUI process. Python subprocesses and
        // the updater still get a real interpreter in the writable environment.
        PyConfig cfg;
        PyConfig_InitIsolatedConfig(&cfg);
        cfg.write_bytecode = 0;
        cfg.parse_argv = 0;
        char *args[] = {"SplaReplay", "--config", (char *)config.fileSystemRepresentation, "gui"};
        PyStatus status = PyConfig_SetBytesArgv(&cfg, 4, args);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&cfg, &cfg.executable, interpreter.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&cfg, &cfg.base_executable, python.fileSystemRepresentation);
        if (!PyStatus_Exception(status))
            status = PyConfig_SetBytesString(&cfg, &cfg.run_module, "splatreplay.cli");
        if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&cfg);
        if (PyStatus_Exception(status))
            fprintf(stderr, "Python: %s\n", status.err_msg ?: "initialization failed");
        PyConfig_Clear(&cfg);
        if (PyStatus_Exception(status)) return showError(@"无法加载随附的运行环境，请重新安装应用。");
        return Py_RunMain();
    }
}
